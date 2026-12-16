from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.catalog.models import Product
from app.catalog.repository import get_active_catalog_version, get_customer_by_id
from app.core.config import MatchConfigName, Settings, get_settings
from app.extraction.ai_extractor import AIExtractor, build_ai_extractor
from app.extraction.ai_schemas import PROMPT_VERSION
from app.extraction.local_runtime import LineExtractor, ModelRegistry
from app.intake.models import LineDecision, MatchRun, Rfq, RfqLine
from app.intake.schemas import (
    CreateRfqRequest,
    LineDecisionResponse,
    MatchRunResponse,
    ProductSummaryResponse,
    RfqDetailResponse,
    RfqLineResponse,
    RfqListItemResponse,
)
from app.intake.splitter import split_raw_text
from app.intake.xlsx_import import ParsedXlsxLine
from app.matching.engine import (
    CONFIG_VERSIONS,
    V2_AI_FIRST_CONFIGS,
    InvalidQuantityError,
    match_text_line,
)
from app.quotes.models import Quote, ReviewEvent
from app.quotes.schemas import QuoteSummaryResponse
from app.quotes.state import (
    evaluate_quote_exportability,
    get_line_consent_state,
    latest_consent_event,
    load_active_product_map,
)


class NotFoundError(LookupError):
    pass


class BatchValidationError(ValueError):
    def __init__(self, message: str, errors: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.errors = errors


def serialize_decision(
    rfq: Rfq, line: RfqLine, dec: LineDecision, catalog_version_code: str
) -> LineDecisionResponse:
    return LineDecisionResponse(
        id=dec.id,
        rfq_line_id=dec.rfq_line_id,
        line_no=line.line_no,
        request_fr=line.request_fr,
        customer=rfq.customer.display_name,
        customer_id=rfq.customer_id,
        catalog_version=catalog_version_code,
        route=dec.route,
        reason_code=dec.reason_code,
        client_ref=dec.client_ref,
        sku=dec.sku,
        requested=dec.requested,
        pack_qty=dec.pack_qty,
        boxes=dec.boxes,
        proposed=dec.proposed,
        extra=dec.extra,
        price_cents_box=dec.price_cents_box,
        total_cents=dec.total_cents,
        currency=dec.currency,
        approval_required=dec.approval_required,
        can_export=dec.can_export,
        clarification_question_fr=dec.clarification_question_fr,
        evidence=list(dec.evidence_json),
        candidates=list(dec.candidates_json),
        rejected_candidates=list(dec.rejected_candidates_json or []),
        conflicts=list(dec.conflicts_json),
        missing_fields=list(dec.missing_fields_json),
        ai_suggestions=list(dec.ai_suggestions_json or []),
        ai_trace=dec.ai_trace_json,
        error_code=dec.error_code,
        error_message=dec.error_message,
    )


def _serialize_run(rfq: Rfq, run: MatchRun) -> MatchRunResponse:
    line_map = {line.id: line for line in rfq.lines}
    decisions_sorted = sorted(run.decisions, key=lambda d: line_map[d.rfq_line_id].line_no)
    items: list[LineDecisionResponse] = []
    blocked = 0
    for dec in decisions_sorted:
        line = line_map[dec.rfq_line_id]
        if dec.route != "DRAFT":
            blocked += 1
        items.append(serialize_decision(rfq, line, dec, run.catalog_version.version_code))
    return MatchRunResponse(
        id=run.id,
        rfq_id=rfq.id,
        catalog_version=run.catalog_version.version_code,
        config_name=run.config_name,
        config_version=run.config_version,
        is_initial=run.is_initial,
        ai_mode=run.ai_mode,
        model_name=run.model_name,
        model_family=run.model_family,
        model_artifact_sha256=run.model_artifact_sha256,
        calibration_version=run.calibration_version,
        prompt_version=run.prompt_version,
        ai_calls_count=run.ai_calls_count,
        ai_real_calls_count=run.ai_real_calls_count,
        ai_errors_count=run.ai_errors_count,
        total_inference_ms=run.total_inference_ms,
        abstained_fields_count=run.abstained_fields_count,
        blocked_lines_count=blocked,
        can_export=False,
        created_at=run.created_at,
        decisions=items,
    )


def load_rfq(session: Session, rfq_id: int) -> Rfq:
    stmt = (
        select(Rfq)
        .options(
            selectinload(Rfq.customer),
            selectinload(Rfq.catalog_version),
            selectinload(Rfq.lines)
            .selectinload(RfqLine.effective_decision)
            .selectinload(LineDecision.match_run)
            .selectinload(MatchRun.catalog_version),
            selectinload(Rfq.match_runs).selectinload(MatchRun.decisions),
            selectinload(Rfq.match_runs).selectinload(MatchRun.catalog_version),
            selectinload(Rfq.quotes).selectinload(Quote.lines),
        )
        .where(Rfq.id == rfq_id)
        .execution_options(populate_existing=True)
    )
    rfq = session.scalar(stmt)
    if rfq is None:
        raise NotFoundError(f"RFQ {rfq_id} not found.")
    return rfq


def _line_matches_active_catalog(
    decision: LineDecision, active_products: dict[str, Product]
) -> bool:
    if decision.sku is None:
        return False
    prod = active_products.get(decision.sku)
    if prod is None:
        return False
    return (
        prod.pack_qty == decision.pack_qty and prod.price_cents_box == decision.price_cents_box
    )


def serialize_rfq(session: Session, rfq: Rfq) -> RfqDetailResponse:
    latest = rfq.match_runs[-1] if rfq.match_runs else None
    active_version, active_products = load_active_product_map(session)

    line_responses: list[RfqLineResponse] = []
    blocked_count = 0
    item_line_count = 0
    for line in sorted(rfq.lines, key=lambda ln: ln.line_no):
        is_item = line.line_intent == "ITEM_LINE"
        if is_item:
            item_line_count += 1
        dec = line.effective_decision
        if dec is None and latest is not None and is_item:
            dec = next((d for d in latest.decisions if d.rfq_line_id == line.id), None)

        consent = get_line_consent_state(
            session, line=line, decision=dec, active_products=active_products
        )
        ready = False
        dec_resp: LineDecisionResponse | None = None
        if dec is not None:
            cv_code = (
                dec.match_run.catalog_version.version_code
                if dec.match_run is not None
                else rfq.catalog_version.version_code
            )
            dec_resp = serialize_decision(rfq, line, dec, cv_code)
            if (
                dec.route == "DRAFT"
                or (dec.route == "PACK_REVIEW" and consent.status == "ACCEPTED")
            ) and _line_matches_active_catalog(dec, active_products):
                ready = True
        if is_item and not ready:
            blocked_count += 1

        line_responses.append(
            RfqLineResponse(
                id=line.id,
                line_no=line.line_no,
                request_fr=line.request_fr,
                line_intent=line.line_intent,
                intent_confidence=line.intent_confidence,
                version=line.version,
                overrides=dict(line.overrides_json) if line.overrides_json else None,
                consent_status=consent.status,
                consented_qty=consent.consented_qty,
                consent_source=consent.consent_source,
                ready_for_quote=ready if is_item else True,
                effective_decision=dec_resp,
            )
        )

    quote_summaries: list[QuoteSummaryResponse] = []
    any_exportable = False
    for q in sorted(rfq.quotes, key=lambda item: item.version):
        can_exp, _reason, _drift = evaluate_quote_exportability(
            q,
            current_rfq_version=rfq.version,
            active_version=active_version,
            active_products=active_products,
        )
        if can_exp:
            any_exportable = True
        quote_summaries.append(
            QuoteSummaryResponse(
                id=q.id,
                quote_number=q.quote_number,
                version=q.version,
                rfq_version=q.rfq_version,
                status=q.status,
                catalog_version_code=q.catalog_version_code,
                total_boxes=q.total_boxes,
                total_pieces=q.total_pieces,
                total_cents=q.total_cents,
                currency=q.currency,
                created_by=q.created_by,
                created_at=q.created_at,
                approved_by=q.approved_by,
                approved_at=q.approved_at,
                can_export=can_exp,
            )
        )

    return RfqDetailResponse(
        id=rfq.id,
        customer_id=rfq.customer_id,
        customer=rfq.customer.display_name,
        catalog_version=rfq.catalog_version.version_code,
        source=rfq.source,
        raw_text=rfq.raw_text,
        notes=rfq.notes,
        version=rfq.version,
        blocked_lines_count=blocked_count,
        ready_for_quote=item_line_count > 0 and blocked_count == 0,
        can_export=any_exportable,
        created_at=rfq.created_at,
        updated_at=rfq.updated_at,
        lines=line_responses,
        latest_run=_serialize_run(rfq, latest) if latest is not None else None,
        quotes=quote_summaries,
    )


def create_rfq(
    session: Session,
    payload: CreateRfqRequest,
    *,
    model_registry: ModelRegistry | None = None,
) -> RfqDetailResponse:
    customer = get_customer_by_id(session, payload.customer_id)
    if customer is None:
        raise NotFoundError(f"Unknown customer_id: {payload.customer_id!r}")

    version = get_active_catalog_version(session)
    if version is None:
        raise LookupError("No active catalog version found; ingest a catalog first.")

    if payload.lines is not None:
        line_texts = [line.strip() for line in payload.lines]
        raw_text = "\n".join(line_texts)
    else:
        assert payload.raw_text is not None
        line_texts = split_raw_text(payload.raw_text)
        raw_text = payload.raw_text

    intents: list[tuple[str, float | None]] = [("ITEM_LINE", None) for _ in line_texts]
    if payload.smart_email_parsing and len(line_texts) > 1 and model_registry is not None:
        clf = model_registry.get_intent_classifier()
        if clf is not None:
            classified, _ms = clf.classify(line_texts)
            intents = [(lbl, conf) for lbl, conf in classified]
            # Fail safe: if every single line was classified non-item, keep them all as ITEM_LINE.
            if not any(lbl == "ITEM_LINE" for lbl, _ in intents):
                intents = [("ITEM_LINE", None) for _ in line_texts]

    rfq = Rfq(
        customer_id=customer.id,
        catalog_version_id=version.id,
        source=payload.source,
        raw_text=raw_text,
        notes=payload.notes,
        version=1,
    )
    session.add(rfq)
    session.flush()

    session.add_all(
        [
            RfqLine(
                rfq_id=rfq.id,
                line_no=idx,
                request_fr=text,
                line_intent=intent_lbl,
                intent_confidence=intent_conf,
                version=1,
            )
            for idx, (text, (intent_lbl, intent_conf)) in enumerate(
                zip(line_texts, intents, strict=True), start=1
            )
        ]
    )
    session.commit()
    return serialize_rfq(session, load_rfq(session, rfq.id))


def get_rfq(session: Session, rfq_id: int) -> RfqDetailResponse:
    return serialize_rfq(session, load_rfq(session, rfq_id))


def create_rfq_from_xlsx_lines(
    session: Session,
    *,
    customer_id: str,
    parsed_lines: list[ParsedXlsxLine],
    notes: str | None = None,
) -> RfqDetailResponse:
    """Create an RFQ from validated XLSX lines, preserving original `line_no` values."""
    customer = get_customer_by_id(session, customer_id)
    if customer is None:
        raise NotFoundError(f"Unknown customer_id: {customer_id!r}")

    version = get_active_catalog_version(session)
    if version is None:
        raise LookupError("No active catalog version found; ingest a catalog first.")

    raw_text = "\n".join(item.request_fr for item in parsed_lines)
    rfq = Rfq(
        customer_id=customer.id,
        catalog_version_id=version.id,
        source="xlsx",
        raw_text=raw_text,
        notes=notes,
        version=1,
    )
    session.add(rfq)
    session.flush()
    session.add_all(
        [
            RfqLine(
                rfq_id=rfq.id,
                line_no=item.line_no,
                request_fr=item.request_fr,
                version=1,
            )
            for item in parsed_lines
        ]
    )
    session.commit()
    return serialize_rfq(session, load_rfq(session, rfq.id))


def list_rfqs(session: Session, *, limit: int = 50) -> list[RfqListItemResponse]:
    """Return recent RFQs with readiness and latest quote status summaries."""
    stmt = (
        select(Rfq)
        .options(
            selectinload(Rfq.customer),
            selectinload(Rfq.catalog_version),
            selectinload(Rfq.lines)
            .selectinload(RfqLine.effective_decision)
            .selectinload(LineDecision.match_run)
            .selectinload(MatchRun.catalog_version),
            selectinload(Rfq.match_runs).selectinload(MatchRun.decisions),
            selectinload(Rfq.match_runs).selectinload(MatchRun.catalog_version),
            selectinload(Rfq.quotes).selectinload(Quote.lines),
        )
        .order_by(Rfq.id.desc())
        .limit(limit)
    )
    rfqs = list(session.scalars(stmt).all())
    items: list[RfqListItemResponse] = []
    for rfq in rfqs:
        detail = serialize_rfq(session, rfq)
        latest_q = detail.quotes[-1] if detail.quotes else None
        items.append(
            RfqListItemResponse(
                id=detail.id,
                customer_id=detail.customer_id,
                customer=detail.customer,
                catalog_version=detail.catalog_version,
                source=detail.source,
                version=detail.version,
                lines_count=len(detail.lines),
                blocked_lines_count=detail.blocked_lines_count,
                ready_for_quote=detail.ready_for_quote,
                can_export=detail.can_export,
                latest_quote_status=latest_q.status if latest_q else None,
                created_at=detail.created_at,
            )
        )
    return items


def list_active_products(
    session: Session, *, query: str | None = None
) -> list[ProductSummaryResponse]:
    """Return active catalog SKUs, optionally filtered by substring on SKU or French name."""
    active_version, active_products = load_active_product_map(session)
    if active_version is None:
        return []
    needle = (query or "").strip().lower()
    products = sorted(active_products.values(), key=lambda p: p.sku)
    if needle:
        products = [
            p
            for p in products
            if needle in p.sku.lower() or needle in p.name_fr.lower()
        ]
    return [
        ProductSummaryResponse(
            sku=p.sku,
            name_fr=p.name_fr,
            head=p.head,
            thread_mm=p.thread_mm,
            length_mm=p.length_mm,
            grade=p.grade,
            pack_qty=p.pack_qty,
            price_cents_box=p.price_cents_box,
            currency=p.currency,
        )
        for p in products
    ]


def split_stored_overrides(
    raw_overrides: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, str | None]:
    if not raw_overrides:
        return None, None
    copied = dict(raw_overrides)
    forced = copied.pop("_forced_sku", None)
    return (copied or None), (str(forced) if forced else None)


def analyze_rfq(
    session: Session,
    rfq_id: int,
    *,
    config_name: MatchConfigName | None = None,
    refresh_catalog: bool = False,
    settings: Settings | None = None,
    ai_extractor: AIExtractor | None = None,
    model_registry: ModelRegistry | None = None,
) -> MatchRunResponse:
    app_settings = settings or get_settings()
    chosen_config: MatchConfigName = config_name or app_settings.default_match_config
    config_version = CONFIG_VERSIONS[chosen_config]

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
        if chosen_config == "baseline_regex":
            effective_ai_mode = "off"
        elif line_extractor is not None:
            effective_ai_mode = "local"
        else:
            effective_ai_mode = "off"
    elif chosen_config == "config_c":
        if ai_extractor is not None:
            extractor = ai_extractor
            effective_ai_mode = "local" if ai_extractor.is_real else "mock"
        else:
            extractor = build_ai_extractor(app_settings)
            effective_ai_mode = (
                "local"
                if extractor.is_real
                else ("mock" if app_settings.ai_mode == "mock" else "off")
            )

    rank_scorer = None
    rank_score_source = "rapidfuzz"
    if app_settings.reranker_mode == "semantic" and registry is not None:
        rr = registry.get_reranker()
        if rr is not None:
            rank_scorer = rr.score_product
            rank_score_source = "semantic_biencoder"

    rfq = load_rfq(session, rfq_id)
    target_catalog_version_id = rfq.catalog_version_id
    if refresh_catalog:
        active = get_active_catalog_version(session)
        if active is None:
            raise LookupError("No active catalog version found.")
        if active.id != rfq.catalog_version_id:
            rfq.catalog_version_id = active.id
            rfq.version += 1
            target_catalog_version_id = active.id

    outputs = []
    validation_errors: list[dict[str, Any]] = []
    for line in rfq.lines:
        if line.line_intent != "ITEM_LINE":
            continue
        attr_overrides, forced_sku = split_stored_overrides(line.overrides_json)
        try:
            out = match_text_line(
                session,
                customer_id=rfq.customer_id,
                request_fr=line.request_fr,
                line_no=line.line_no,
                catalog_version_id=target_catalog_version_id,
                config_name=chosen_config,
                ai_extractor=extractor,
                line_extractor=line_extractor,
                rank_scorer=rank_scorer,
                rank_score_source=rank_score_source,
                overrides=attr_overrides,
                forced_sku=forced_sku,
            )
            outputs.append((line, out))
        except InvalidQuantityError as exc:
            for err in exc.errors:
                validation_errors.append(
                    {
                        "line_no": line.line_no,
                        "raw_value": err.raw_value,
                        "source_text": err.source_text,
                        "start": err.start,
                        "end": err.end,
                        "reason": err.reason,
                    }
                )

    if validation_errors:
        session.rollback()
        raise BatchValidationError(
            "Invalid quantity detected in RFQ line(s).", validation_errors
        )

    ai_calls = 0
    ai_real_calls = 0
    ai_errors = 0
    total_ms = 0.0
    has_ms = False
    abstained_total = 0
    model_used: str | None = None
    model_family: str | None = None
    artifact_sha: str | None = None
    cal_ver: str | None = None
    for _line, out in outputs:
        trace = out.ai_trace
        if not trace:
            continue
        st = trace.get("status")
        if st not in {"skipped", "disabled"}:
            ai_calls += 1
            if trace.get("is_real_call"):
                ai_real_calls += 1
            if st != "ok":
                ai_errors += 1
            if trace.get("latency_ms") is not None:
                total_ms += float(trace["latency_ms"])
                has_ms = True
            abstained_total += len(trace.get("abstained_fields") or [])
            if trace.get("model"):
                model_used = str(trace["model"])
            if trace.get("model_family"):
                model_family = str(trace["model_family"])
            if trace.get("artifact_sha256"):
                artifact_sha = str(trace["artifact_sha256"])
            if trace.get("calibration_version"):
                cal_ver = str(trace["calibration_version"])

    prior_runs = (
        session.scalar(select(func.count(MatchRun.id)).where(MatchRun.rfq_id == rfq.id)) or 0
    )
    run = MatchRun(
        rfq_id=rfq.id,
        catalog_version_id=target_catalog_version_id,
        config_name=chosen_config,
        config_version=config_version,
        is_initial=(prior_runs == 0),
        ai_mode=effective_ai_mode,
        model_name=model_used,
        model_family=model_family,
        model_artifact_sha256=artifact_sha,
        calibration_version=cal_ver,
        prompt_version=PROMPT_VERSION if chosen_config == "config_c" else None,
        ai_calls_count=ai_calls,
        ai_real_calls_count=ai_real_calls,
        ai_errors_count=ai_errors,
        total_inference_ms=round(total_ms, 3) if has_ms else None,
        abstained_fields_count=abstained_total,
    )
    session.add(run)
    session.flush()

    created_pairs: list[tuple[RfqLine, LineDecision]] = []
    for line, out in outputs:
        dec = LineDecision(
            match_run_id=run.id,
            rfq_line_id=line.id,
            route=out.route,
            reason_code=out.reason_code,
            client_ref=out.client_ref,
            sku=out.sku,
            requested=out.requested,
            pack_qty=out.pack_qty,
            boxes=out.boxes,
            proposed=out.proposed,
            extra=out.extra,
            price_cents_box=out.price_cents_box,
            total_cents=out.total_cents,
            currency=out.currency,
            approval_required=out.approval_required,
            can_export=out.can_export,
            clarification_question_fr=out.clarification_question_fr,
            evidence_json=out.evidence,
            candidates_json=[c.model_dump() for c in out.candidates],
            rejected_candidates_json=[c.model_dump() for c in out.rejected_candidates],
            conflicts_json=[c.model_dump() for c in out.conflicts],
            missing_fields_json=out.missing_fields,
            ai_suggestions_json=out.ai_suggestions,
            ai_trace_json=out.ai_trace,
            error_code=out.error_code,
            error_message=out.error_message,
        )
        session.add(dec)
        created_pairs.append((line, dec))
    session.flush()

    # Point effective_decision_id and emit invalidation events if prior consent drifted.
    for line, dec in created_pairs:
        prev_consent = latest_consent_event(session, line.id)
        if prev_consent is not None and prev_consent.event_type == "PACK_CONSENT_ACCEPTED":
            changed = (
                dec.route != "PACK_REVIEW"
                or prev_consent.consented_sku != dec.sku
                or prev_consent.consented_qty != dec.proposed
                or prev_consent.consented_price_cents_box != dec.price_cents_box
                or prev_consent.consented_total_cents != dec.total_cents
                or prev_consent.consented_catalog_version_id != target_catalog_version_id
            )
            if changed:
                session.add(
                    ReviewEvent(
                        rfq_id=rfq.id,
                        rfq_line_id=line.id,
                        event_type="PACK_CONSENT_INVALIDATED",
                        actor="system",
                        actor_role="system",
                        reason="Re-analysis updated SKU, quantity, price, or catalog version.",
                        before_json={
                            "sku": prev_consent.consented_sku,
                            "proposed": prev_consent.consented_qty,
                            "price_cents_box": prev_consent.consented_price_cents_box,
                            "total_cents": prev_consent.consented_total_cents,
                        },
                        after_json={
                            "route": dec.route,
                            "sku": dec.sku,
                            "proposed": dec.proposed,
                            "price_cents_box": dec.price_cents_box,
                            "total_cents": dec.total_cents,
                        },
                        consented_line_version=line.version,
                        consented_catalog_version_id=target_catalog_version_id,
                    )
                )
        line.effective_decision_id = dec.id

    run_id = run.id
    session.commit()

    refreshed = load_rfq(session, rfq.id)
    saved_run = next(r for r in refreshed.match_runs if r.id == run_id)
    return _serialize_run(refreshed, saved_run)
