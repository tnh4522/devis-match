"""Transactional services for exception reviews, pack consents, quotes, and approval."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.catalog.models import Product, utcnow
from app.catalog.repository import get_active_catalog_version
from app.core.auth import Actor
from app.core.config import MatchConfigName, Settings, get_settings
from app.extraction.ai_extractor import AIExtractor, build_ai_extractor
from app.extraction.ai_schemas import PROMPT_VERSION
from app.extraction.local_runtime import LineExtractor, ModelRegistry
from app.intake.models import LineDecision, MatchRun, Rfq, RfqLine
from app.intake.schemas import RfqDetailResponse
from app.intake.service import (
    BatchValidationError,
    NotFoundError,
    load_rfq,
    serialize_rfq,
    split_stored_overrides,
)
from app.matching.engine import (
    CONFIG_VERSIONS,
    V2_AI_FIRST_CONFIGS,
    InvalidQuantityError,
    match_text_line,
)
from app.quotes.models import Quote, QuoteLine, ReviewEvent
from app.quotes.schemas import (
    ApproveQuoteRequest,
    CreateQuoteRequest,
    LineReviewRequest,
    PackConsentRequest,
    QuoteDetailResponse,
    QuoteLineResponse,
    ReviewEventResponse,
)
from app.quotes.state import (
    evaluate_quote_exportability,
    get_line_consent_state,
    latest_consent_event,
    load_active_product_map,
)


class ConflictError(Exception):
    def __init__(
        self,
        message: str,
        *,
        code: str = "VERSION_CONFLICT",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


class ForbiddenError(Exception):
    pass


def _decision_snapshot(dec: LineDecision | None) -> dict[str, Any] | None:
    if dec is None:
        return None
    return {
        "route": dec.route,
        "reason_code": dec.reason_code,
        "client_ref": dec.client_ref,
        "sku": dec.sku,
        "requested": dec.requested,
        "pack_qty": dec.pack_qty,
        "boxes": dec.boxes,
        "proposed": dec.proposed,
        "extra": dec.extra,
        "price_cents_box": dec.price_cents_box,
        "total_cents": dec.total_cents,
    }


def _atomic_bump_rfq_version(session: Session, rfq_id: int, expected_version: int) -> None:
    res = session.execute(
        update(Rfq)
        .where(Rfq.id == rfq_id, Rfq.version == expected_version)
        .values(version=expected_version + 1, updated_at=utcnow())
    )
    if res.rowcount != 1:
        current = session.scalar(select(Rfq.version).where(Rfq.id == rfq_id))
        session.rollback()
        if current is None:
            raise NotFoundError(f"RFQ {rfq_id} not found.")
        raise ConflictError(
            f"Stale expected_version {expected_version}; current RFQ version is {current}. "
            "Reload and retry.",
            code="VERSION_CONFLICT",
            details={"expected_version": expected_version, "current_version": current},
        )


def _supersede_pending_quotes(
    session: Session, *, rfq_id: int, actor: Actor, reason: str
) -> None:
    pending = session.scalars(
        select(Quote).where(Quote.rfq_id == rfq_id, Quote.status == "PENDING_APPROVAL")
    ).all()
    for q in pending:
        q.status = "SUPERSEDED"
        session.add(
            ReviewEvent(
                rfq_id=rfq_id,
                quote_id=q.id,
                event_type="QUOTE_SUPERSEDED",
                actor=actor.id,
                actor_role=actor.role,
                reason=reason,
                before_json={"status": "PENDING_APPROVAL", "quote_version": q.version},
                after_json={"status": "SUPERSEDED", "quote_version": q.version},
            )
        )


def _copy_decision_to_run(run_id: int, prev: LineDecision) -> LineDecision:
    return LineDecision(
        match_run_id=run_id,
        rfq_line_id=prev.rfq_line_id,
        route=prev.route,
        reason_code=prev.reason_code,
        client_ref=prev.client_ref,
        sku=prev.sku,
        requested=prev.requested,
        pack_qty=prev.pack_qty,
        boxes=prev.boxes,
        proposed=prev.proposed,
        extra=prev.extra,
        price_cents_box=prev.price_cents_box,
        total_cents=prev.total_cents,
        currency=prev.currency,
        approval_required=prev.approval_required,
        can_export=prev.can_export,
        clarification_question_fr=prev.clarification_question_fr,
        evidence_json=list(prev.evidence_json),
        candidates_json=list(prev.candidates_json),
        rejected_candidates_json=list(prev.rejected_candidates_json or []),
        conflicts_json=list(prev.conflicts_json),
        missing_fields_json=list(prev.missing_fields_json),
        ai_suggestions_json=list(prev.ai_suggestions_json or []),
        ai_trace_json=prev.ai_trace_json,
        error_code=prev.error_code,
        error_message=prev.error_message,
    )


def review_line(
    session: Session,
    line_id: int,
    payload: LineReviewRequest,
    actor: Actor,
    *,
    settings: Settings | None = None,
    ai_extractor: AIExtractor | None = None,
    model_registry: ModelRegistry | None = None,
) -> RfqDetailResponse:
    """Apply a sourced review override or manual SKU selection with optimistic locking."""
    line = session.get(RfqLine, line_id)
    if line is None:
        raise NotFoundError(f"RFQ line {line_id} not found.")
    rfq_id = line.rfq_id

    app_settings = settings or get_settings()
    chosen_config: MatchConfigName = payload.config_name or app_settings.default_match_config

    # Atomic optimistic lock on RFQ version (serializes concurrent PostgreSQL writers).
    _atomic_bump_rfq_version(session, rfq_id, payload.expected_version)

    rfq = load_rfq(session, rfq_id)
    target_line = next(ln for ln in rfq.lines if ln.id == line_id)
    prev_decision = target_line.effective_decision
    if prev_decision is None and rfq.match_runs:
        prev_decision = next(
            (d for d in rfq.match_runs[-1].decisions if d.rfq_line_id == line_id), None
        )
    prev_overrides = dict(target_line.overrides_json) if target_line.overrides_json else {}

    new_overrides = dict(prev_overrides)
    if payload.overrides is not None:
        for field_name in payload.overrides.model_fields_set:
            val = getattr(payload.overrides, field_name)
            new_overrides[field_name] = val

    if "forced_sku" in payload.model_fields_set:
        if payload.forced_sku and payload.forced_sku.strip():
            new_overrides["_forced_sku"] = payload.forced_sku.strip()
        else:
            new_overrides.pop("_forced_sku", None)

    active_catalog = get_active_catalog_version(session)
    if active_catalog is None:
        session.rollback()
        raise LookupError("No active catalog version found.")

    attr_overrides, forced_sku = split_stored_overrides(new_overrides)
    if forced_sku is not None:
        sku_exists = session.scalar(
            select(Product.id).where(
                Product.catalog_version_id == active_catalog.id,
                Product.sku == forced_sku,
            )
        )
        if sku_exists is None:
            session.rollback()
            raise ValueError(
                f"SKU {forced_sku!r} does not exist in active catalog "
                f"{active_catalog.version_code!r}."
            )

    registry = model_registry
    if registry is None and app_settings.model_bundle_dir:
        registry = ModelRegistry(app_settings.model_bundle_dir)

    extractor: AIExtractor | None = None
    line_extractor: LineExtractor | None = None
    effective_ai_mode = "off"
    if chosen_config in V2_AI_FIRST_CONFIGS:
        if registry is not None:
            line_extractor = registry.get_extractor(chosen_config)
        elif chosen_config == "baseline_regex":
            line_extractor = ModelRegistry(None).get_extractor("baseline_regex")
        effective_ai_mode = (
            "off" if chosen_config == "baseline_regex" else ("local" if line_extractor else "off")
        )
    elif chosen_config == "config_c" and forced_sku is None:
        extractor = ai_extractor if ai_extractor is not None else build_ai_extractor(app_settings)
        effective_ai_mode = (
            "local"
            if extractor.is_real
            else ("mock" if app_settings.ai_mode == "mock" or ai_extractor is not None else "off")
        )

    rank_scorer = None
    rank_score_source = "rapidfuzz"
    if app_settings.reranker_mode == "semantic" and registry is not None:
        rr = registry.get_reranker()
        if rr is not None:
            rank_scorer = rr.score_product
            rank_score_source = "semantic_biencoder"

    try:
        new_out = match_text_line(
            session,
            customer_id=rfq.customer_id,
            request_fr=target_line.request_fr,
            line_no=target_line.line_no,
            catalog_version_id=active_catalog.id,
            config_name=chosen_config,
            ai_extractor=extractor,
            line_extractor=line_extractor,
            rank_scorer=rank_scorer,
            rank_score_source=rank_score_source,
            overrides=attr_overrides,
            forced_sku=forced_sku,
        )
    except InvalidQuantityError as exc:
        session.rollback()
        raise BatchValidationError(
            "Invalid quantity after applying review override.",
            [
                {
                    "line_no": target_line.line_no,
                    "raw_value": e.raw_value,
                    "source_text": e.source_text,
                    "start": e.start,
                    "end": e.end,
                    "reason": e.reason,
                }
                for e in exc.errors
            ],
        ) from exc

    target_line.version += 1
    target_line.overrides_json = new_overrides or None
    rfq.catalog_version_id = active_catalog.id

    prior_runs = (
        session.scalar(select(func.count(MatchRun.id)).where(MatchRun.rfq_id == rfq.id)) or 0
    )
    run = MatchRun(
        rfq_id=rfq.id,
        catalog_version_id=active_catalog.id,
        config_name=chosen_config,
        config_version=CONFIG_VERSIONS[chosen_config],
        is_initial=(prior_runs == 0),
        ai_mode=effective_ai_mode,
        prompt_version=PROMPT_VERSION if chosen_config == "config_c" else None,
    )
    session.add(run)
    session.flush()

    new_dec = LineDecision(
        match_run_id=run.id,
        rfq_line_id=target_line.id,
        route=new_out.route,
        reason_code=new_out.reason_code,
        client_ref=new_out.client_ref,
        sku=new_out.sku,
        requested=new_out.requested,
        pack_qty=new_out.pack_qty,
        boxes=new_out.boxes,
        proposed=new_out.proposed,
        extra=new_out.extra,
        price_cents_box=new_out.price_cents_box,
        total_cents=new_out.total_cents,
        currency=new_out.currency,
        approval_required=new_out.approval_required,
        can_export=new_out.can_export,
        clarification_question_fr=new_out.clarification_question_fr,
        evidence_json=new_out.evidence,
        candidates_json=[c.model_dump() for c in new_out.candidates],
        rejected_candidates_json=[c.model_dump() for c in new_out.rejected_candidates],
        conflicts_json=[c.model_dump() for c in new_out.conflicts],
        missing_fields_json=new_out.missing_fields,
        ai_suggestions_json=new_out.ai_suggestions,
        ai_trace_json=new_out.ai_trace,
        error_code=new_out.error_code,
        error_message=new_out.error_message,
    )
    session.add(new_dec)

    # Carry unchanged sibling lines into the new run so latest_run remains a full snapshot.
    for other in rfq.lines:
        if other.id == target_line.id:
            continue
        other_dec = other.effective_decision
        if other_dec is not None:
            session.add(_copy_decision_to_run(run.id, other_dec))
    session.flush()

    target_line.effective_decision_id = new_dec.id

    event_type = "LINE_SKU_OVERRIDDEN" if forced_sku is not None else "LINE_REVIEW_UPDATED"
    session.add(
        ReviewEvent(
            rfq_id=rfq.id,
            rfq_line_id=target_line.id,
            event_type=event_type,
            actor=actor.id,
            actor_role=actor.role,
            reason=payload.reason,
            before_json={
                "line_version": target_line.version - 1,
                "overrides": prev_overrides,
                "decision": _decision_snapshot(prev_decision),
            },
            after_json={
                "line_version": target_line.version,
                "overrides": new_overrides,
                "decision": _decision_snapshot(new_dec),
            },
        )
    )

    prev_consent = latest_consent_event(session, target_line.id)
    if prev_consent is not None and prev_consent.event_type == "PACK_CONSENT_ACCEPTED":
        session.add(
            ReviewEvent(
                rfq_id=rfq.id,
                rfq_line_id=target_line.id,
                event_type="PACK_CONSENT_INVALIDATED",
                actor="system",
                actor_role="system",
                reason="Line was modified during review; prior pack consent invalidated.",
                before_json={
                    "sku": prev_consent.consented_sku,
                    "consented_qty": prev_consent.consented_qty,
                    "price_cents_box": prev_consent.consented_price_cents_box,
                    "total_cents": prev_consent.consented_total_cents,
                },
                after_json=_decision_snapshot(new_dec),
                consented_line_version=target_line.version,
                consented_catalog_version_id=active_catalog.id,
            )
        )

    _supersede_pending_quotes(
        session,
        rfq_id=rfq.id,
        actor=actor,
        reason=f"Line {target_line.line_no} edited ({event_type}).",
    )

    session.commit()
    return serialize_rfq(session, load_rfq(session, rfq.id))


def record_pack_consent(
    session: Session,
    line_id: int,
    payload: PackConsentRequest,
    actor: Actor,
) -> RfqDetailResponse:
    """Record customer acceptance or rejection of a PACK_REVIEW whole-box proposal."""
    line = session.get(RfqLine, line_id)
    if line is None:
        raise NotFoundError(f"RFQ line {line_id} not found.")
    rfq_id = line.rfq_id

    _atomic_bump_rfq_version(session, rfq_id, payload.expected_version)

    rfq = load_rfq(session, rfq_id)
    target_line = next(ln for ln in rfq.lines if ln.id == line_id)
    dec = target_line.effective_decision
    if dec is None:
        session.rollback()
        raise ConflictError(
            "Line has not been analyzed yet; run analysis before recording consent.",
            code="LINE_NOT_ANALYZED",
        )
    if dec.route != "PACK_REVIEW" or dec.sku is None or dec.proposed is None:
        session.rollback()
        raise ConflictError(
            f"Pack consent applies only to PACK_REVIEW lines (current route: {dec.route}).",
            code="INVALID_LINE_ROUTE",
        )

    active_version, active_products = load_active_product_map(session)
    if payload.accepted:
        if payload.consented_qty is None:
            session.rollback()
            raise ValueError("consented_qty is required when accepted is true.")
        if payload.consented_qty != dec.proposed:
            session.rollback()
            raise ValueError(
                f"consented_qty ({payload.consented_qty}) must match the proposed whole-box "
                f"quantity ({dec.proposed}). To change quantity, submit a line review first."
            )
        active_prod = active_products.get(dec.sku)
        if (
            active_version is None
            or active_prod is None
            or active_prod.pack_qty != dec.pack_qty
            or active_prod.price_cents_box != dec.price_cents_box
        ):
            session.rollback()
            raise ConflictError(
                "Active catalog price or pack size changed; re-analyze with refresh_catalog=true "
                "before recording consent.",
                code="CATALOG_PRICE_CHANGED",
                details={
                    "sku": dec.sku,
                    "decision_price_cents_box": dec.price_cents_box,
                    "active_price_cents_box": (
                        active_prod.price_cents_box if active_prod else None
                    ),
                },
            )
        session.add(
            ReviewEvent(
                rfq_id=rfq.id,
                rfq_line_id=target_line.id,
                event_type="PACK_CONSENT_ACCEPTED",
                actor=actor.id,
                actor_role=actor.role,
                reason=payload.reason,
                before_json={"requested": dec.requested, "proposed": dec.proposed},
                after_json={"consented_qty": payload.consented_qty, "total_cents": dec.total_cents},
                consent_source=payload.consent_source,
                consented_qty=payload.consented_qty,
                consented_sku=dec.sku,
                consented_price_cents_box=dec.price_cents_box,
                consented_total_cents=dec.total_cents,
                consented_line_version=target_line.version,
                consented_catalog_version_id=active_version.id,
            )
        )
    else:
        session.add(
            ReviewEvent(
                rfq_id=rfq.id,
                rfq_line_id=target_line.id,
                event_type="PACK_CONSENT_REJECTED",
                actor=actor.id,
                actor_role=actor.role,
                reason=payload.reason,
                before_json={"requested": dec.requested, "proposed": dec.proposed},
                after_json={"accepted": False},
                consent_source=payload.consent_source,
                consented_qty=payload.consented_qty,
                consented_sku=dec.sku,
                consented_line_version=target_line.version,
            )
        )
        _supersede_pending_quotes(
            session,
            rfq_id=rfq.id,
            actor=actor,
            reason=f"Pack consent rejected on line {target_line.line_no}.",
        )

    session.commit()
    return serialize_rfq(session, load_rfq(session, rfq.id))


def _load_quote(session: Session, quote_id: int) -> Quote:
    stmt = (
        select(Quote)
        .options(selectinload(Quote.lines), selectinload(Quote.rfq))
        .where(Quote.id == quote_id)
        .execution_options(populate_existing=True)
    )
    quote = session.scalar(stmt)
    if quote is None:
        raise NotFoundError(f"Quote {quote_id} not found.")
    return quote


def _serialize_quote(session: Session, quote: Quote) -> QuoteDetailResponse:
    active_version, active_products = load_active_product_map(session)
    can_exp, block_reason, drift = evaluate_quote_exportability(
        quote,
        current_rfq_version=quote.rfq.version,
        active_version=active_version,
        active_products=active_products,
    )
    return QuoteDetailResponse(
        id=quote.id,
        quote_number=quote.quote_number,
        rfq_id=quote.rfq_id,
        version=quote.version,
        rfq_version=quote.rfq_version,
        customer_id=quote.customer_id,
        customer_display_name=quote.customer_display_name,
        catalog_version_code=quote.catalog_version_code,
        status=quote.status,
        currency=quote.currency,
        total_boxes=quote.total_boxes,
        total_pieces=quote.total_pieces,
        total_cents=quote.total_cents,
        created_by=quote.created_by,
        created_at=quote.created_at,
        approved_by=quote.approved_by,
        approved_at=quote.approved_at,
        notes=quote.notes,
        can_export=can_exp,
        export_block_reason=block_reason,
        catalog_drift=drift,
        lines=[
            QuoteLineResponse(
                id=ln.id,
                line_no=ln.line_no,
                rfq_line_id=ln.rfq_line_id,
                source_decision_id=ln.source_decision_id,
                sku=ln.sku,
                name_fr=ln.name_fr,
                client_ref=ln.client_ref,
                requested_qty=ln.requested_qty,
                pack_qty=ln.pack_qty,
                boxes=ln.boxes,
                delivered_qty=ln.delivered_qty,
                price_cents_box=ln.price_cents_box,
                total_cents=ln.total_cents,
                currency=ln.currency,
                pack_consent_event_id=ln.pack_consent_event_id,
            )
            for ln in sorted(quote.lines, key=lambda x: x.line_no)
        ],
    )


def create_quote_snapshot(
    session: Session,
    rfq_id: int,
    payload: CreateQuoteRequest,
    actor: Actor,
) -> QuoteDetailResponse:
    """Create an immutable quote snapshot once every RFQ line is ready and current."""
    # Lock RFQ row on PostgreSQL so version check and quote numbering are race-free.
    lock_stmt = select(Rfq.version).where(Rfq.id == rfq_id)
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        lock_stmt = lock_stmt.with_for_update()
    current_version = session.scalar(lock_stmt)
    if current_version is None:
        raise NotFoundError(f"RFQ {rfq_id} not found.")
    if current_version != payload.expected_version:
        session.rollback()
        raise ConflictError(
            f"Stale expected_version {payload.expected_version}; current RFQ version is "
            f"{current_version}.",
            code="VERSION_CONFLICT",
            details={
                "expected_version": payload.expected_version,
                "current_version": current_version,
            },
        )

    rfq = load_rfq(session, rfq_id)
    if not rfq.lines:
        session.rollback()
        raise ConflictError("Cannot create a quote for an empty RFQ.", code="EMPTY_RFQ")

    active_version, active_products = load_active_product_map(session)
    if active_version is None:
        session.rollback()
        raise LookupError("No active catalog version found.")

    blocked: list[dict[str, Any]] = []
    drift: list[dict[str, Any]] = []
    prepared: list[tuple[RfqLine, LineDecision, Product, int | None]] = []

    item_lines = [
        ln for ln in sorted(rfq.lines, key=lambda ln: ln.line_no) if ln.line_intent == "ITEM_LINE"
    ]
    if not item_lines:
        session.rollback()
        raise ConflictError("Cannot create a quote without any ITEM_LINE.", code="EMPTY_RFQ")

    for line in item_lines:
        dec = line.effective_decision
        if dec is None:
            blocked.append({"line_no": line.line_no, "reason": "NOT_ANALYZED"})
            continue
        if dec.route not in {"DRAFT", "PACK_REVIEW"} or dec.sku is None:
            blocked.append(
                {
                    "line_no": line.line_no,
                    "route": dec.route,
                    "reason": dec.reason_code,
                }
            )
            continue

        prod = active_products.get(dec.sku)
        if prod is None:
            drift.append(
                {
                    "line_no": line.line_no,
                    "sku": dec.sku,
                    "field": "sku",
                    "decision_value": dec.sku,
                    "active_value": None,
                }
            )
            continue
        if prod.pack_qty != dec.pack_qty or prod.price_cents_box != dec.price_cents_box:
            drift.append(
                {
                    "line_no": line.line_no,
                    "sku": dec.sku,
                    "decision_pack_qty": dec.pack_qty,
                    "active_pack_qty": prod.pack_qty,
                    "decision_price_cents_box": dec.price_cents_box,
                    "active_price_cents_box": prod.price_cents_box,
                }
            )
            continue

        consent_event_id: int | None = None
        if dec.route == "PACK_REVIEW":
            c_state = get_line_consent_state(
                session, line=line, decision=dec, active_products=active_products
            )
            if c_state.status != "ACCEPTED":
                blocked.append(
                    {
                        "line_no": line.line_no,
                        "route": dec.route,
                        "reason": f"PACK_CONSENT_{c_state.status}",
                    }
                )
                continue
            consent_event_id = c_state.event_id

        prepared.append((line, dec, prod, consent_event_id))

    if drift:
        session.rollback()
        raise ConflictError(
            "Active catalog price or pack size changed since analysis; "
            "re-analyze with refresh_catalog=true first.",
            code="CATALOG_PRICE_CHANGED",
            details={"drift": drift},
        )
    if blocked:
        session.rollback()
        raise ConflictError(
            f"Cannot create quote: {len(blocked)} line(s) are still blocked.",
            code="RFQ_HAS_BLOCKED_LINES",
            details={"blocked_lines": blocked},
        )

    _supersede_pending_quotes(
        session,
        rfq_id=rfq.id,
        actor=actor,
        reason="Superseded by a newer quote snapshot.",
    )

    max_ver = session.scalar(select(func.max(Quote.version)).where(Quote.rfq_id == rfq.id)) or 0
    next_ver = max_ver + 1

    total_boxes = sum(int(dec.boxes or 0) for _l, dec, _p, _c in prepared)
    total_pieces = sum(int(dec.proposed or 0) for _l, dec, _p, _c in prepared)
    total_cents = sum(int(dec.total_cents or 0) for _l, dec, _p, _c in prepared)

    quote = Quote(
        quote_number=f"DM-Q-{rfq.id:05d}-V{next_ver}",
        rfq_id=rfq.id,
        version=next_ver,
        rfq_version=rfq.version,
        customer_id=rfq.customer_id,
        customer_display_name=rfq.customer.display_name,
        catalog_version_id=active_version.id,
        catalog_version_code=active_version.version_code,
        status="PENDING_APPROVAL",
        currency="EUR",
        total_boxes=total_boxes,
        total_pieces=total_pieces,
        total_cents=total_cents,
        created_by=actor.id,
        notes=payload.notes,
    )
    session.add(quote)
    session.flush()

    # Keep every source RFQ line as its own QuoteLine (never merge duplicate SKUs).
    session.add_all(
        [
            QuoteLine(
                quote_id=quote.id,
                line_no=idx,
                rfq_line_id=line.id,
                source_decision_id=dec.id,
                sku=prod.sku,
                name_fr=prod.name_fr,
                client_ref=dec.client_ref,
                requested_qty=int(dec.requested or 0),
                pack_qty=int(dec.pack_qty or 0),
                boxes=int(dec.boxes or 0),
                delivered_qty=int(dec.proposed or 0),
                price_cents_box=int(dec.price_cents_box or 0),
                total_cents=int(dec.total_cents or 0),
                currency="EUR",
                pack_consent_event_id=consent_event_id,
            )
            for idx, (line, dec, prod, consent_event_id) in enumerate(prepared, start=1)
        ]
    )

    session.add(
        ReviewEvent(
            rfq_id=rfq.id,
            quote_id=quote.id,
            event_type="QUOTE_CREATED",
            actor=actor.id,
            actor_role=actor.role,
            reason=f"Created quote snapshot {quote.quote_number}.",
            after_json={
                "quote_number": quote.quote_number,
                "rfq_version": rfq.version,
                "catalog_version": active_version.version_code,
                "lines_count": len(prepared),
                "total_boxes": total_boxes,
                "total_pieces": total_pieces,
                "total_cents": total_cents,
            },
        )
    )

    quote_id = quote.id
    session.commit()
    return _serialize_quote(session, _load_quote(session, quote_id))


def get_quote_detail(session: Session, quote_id: int) -> QuoteDetailResponse:
    return _serialize_quote(session, _load_quote(session, quote_id))


def approve_quote(
    session: Session,
    quote_id: int,
    payload: ApproveQuoteRequest,
    actor: Actor,
) -> QuoteDetailResponse:
    """Atomically approve a PENDING_APPROVAL quote with role and separation-of-duties checks."""
    if actor.role != "approver":
        raise ForbiddenError("Only an approver can approve quotes.")

    quote = _load_quote(session, quote_id)
    if actor.id == quote.created_by:
        raise ForbiddenError(
            "Separation of duties violation: the quote creator cannot self-approve."
        )

    # Lock RFQ row on PostgreSQL so approval cannot race with an in-flight RFQ edit.
    lock_stmt = select(Rfq.version).where(Rfq.id == quote.rfq_id)
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        lock_stmt = lock_stmt.with_for_update()
    current_rfq_version = session.scalar(lock_stmt)
    if current_rfq_version is None:
        session.rollback()
        raise NotFoundError(f"RFQ {quote.rfq_id} not found.")

    if (
        payload.expected_version != current_rfq_version
        or quote.rfq_version != current_rfq_version
    ):
        session.rollback()
        raise ConflictError(
            f"Cannot approve stale quote version (expected={payload.expected_version}, "
            f"quote.rfq_version={quote.rfq_version}, current={current_rfq_version}).",
            code="VERSION_CONFLICT",
            details={
                "expected_version": payload.expected_version,
                "quote_rfq_version": quote.rfq_version,
                "current_rfq_version": current_rfq_version,
            },
        )

    if quote.status != "PENDING_APPROVAL":
        session.rollback()
        raise ConflictError(
            f"Quote status is {quote.status}; only PENDING_APPROVAL quotes can be approved.",
            code="INVALID_QUOTE_STATUS",
        )

    active_version, active_products = load_active_product_map(session)
    _exp, _reason, drift = evaluate_quote_exportability(
        quote,
        current_rfq_version=current_rfq_version,
        active_version=active_version,
        active_products=active_products,
    )
    if drift:
        session.rollback()
        raise ConflictError(
            "Active catalog price or pack size changed before approval; "
            "re-analyze and create a new quote snapshot.",
            code="CATALOG_PRICE_CHANGED",
            details={"drift": [d.model_dump() for d in drift]},
        )

    now = utcnow()
    res = session.execute(
        update(Quote)
        .where(
            Quote.id == quote_id,
            Quote.status == "PENDING_APPROVAL",
            Quote.rfq_version == current_rfq_version,
        )
        .values(status="APPROVED", approved_by=actor.id, approved_at=now)
    )
    if res.rowcount != 1:
        session.rollback()
        raise ConflictError(
            "Quote was already modified concurrently; reload and retry.",
            code="VERSION_CONFLICT",
        )

    session.add(
        ReviewEvent(
            rfq_id=quote.rfq_id,
            quote_id=quote.id,
            event_type="QUOTE_APPROVED",
            actor=actor.id,
            actor_role=actor.role,
            reason=payload.reason,
            before_json={"status": "PENDING_APPROVAL"},
            after_json={
                "status": "APPROVED",
                "approved_by": actor.id,
                "total_cents": quote.total_cents,
                "catalog_version": quote.catalog_version_code,
            },
        )
    )
    session.commit()
    return _serialize_quote(session, _load_quote(session, quote_id))


def load_exportable_quote(session: Session, quote_id: int) -> Quote:
    """Load an approved quote and verify it is still valid for export."""
    quote = _load_quote(session, quote_id)
    active_version, active_products = load_active_product_map(session)
    can_exp, reason, drift = evaluate_quote_exportability(
        quote,
        current_rfq_version=quote.rfq.version,
        active_version=active_version,
        active_products=active_products,
    )
    if not can_exp:
        code = (
            "CATALOG_PRICE_CHANGED"
            if drift
            else ("QUOTE_NOT_APPROVED" if quote.status != "APPROVED" else "VERSION_CONFLICT")
        )
        raise ConflictError(
            reason or "Quote cannot be exported.",
            code=code,
            details={"drift": [d.model_dump() for d in drift]},
        )
    return quote


def list_rfq_events(session: Session, rfq_id: int) -> list[ReviewEventResponse]:
    exists = session.scalar(select(Rfq.id).where(Rfq.id == rfq_id))
    if exists is None:
        raise NotFoundError(f"RFQ {rfq_id} not found.")
    events = session.scalars(
        select(ReviewEvent).where(ReviewEvent.rfq_id == rfq_id).order_by(ReviewEvent.id.asc())
    ).all()
    return [
        ReviewEventResponse(
            id=ev.id,
            rfq_id=ev.rfq_id,
            rfq_line_id=ev.rfq_line_id,
            quote_id=ev.quote_id,
            event_type=ev.event_type,
            actor=ev.actor,
            actor_role=ev.actor_role,
            reason=ev.reason,
            before=ev.before_json,
            after=ev.after_json,
            consent_source=ev.consent_source,
            consented_qty=ev.consented_qty,
            consented_sku=ev.consented_sku,
            consented_price_cents_box=ev.consented_price_cents_box,
            consented_total_cents=ev.consented_total_cents,
            consented_line_version=ev.consented_line_version,
            consented_catalog_version_id=ev.consented_catalog_version_id,
            created_at=ev.created_at,
        )
        for ev in events
    ]
