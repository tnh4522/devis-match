from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.catalog.repository import get_active_catalog_version, get_customer_by_id
from app.intake.models import LineDecision, MatchRun, Rfq, RfqLine
from app.intake.schemas import (
    CreateRfqRequest,
    LineDecisionResponse,
    MatchRunResponse,
    RfqDetailResponse,
    RfqLineResponse,
)
from app.intake.splitter import split_raw_text
from app.matching.engine import (
    BASELINE_A_CONFIG_NAME,
    BASELINE_A_CONFIG_VERSION,
    InvalidQuantityError,
    match_text_line,
)


class NotFoundError(LookupError):
    pass


class BatchValidationError(ValueError):
    def __init__(self, message: str, errors: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.errors = errors


def _serialize_run(rfq: Rfq, run: MatchRun) -> MatchRunResponse:
    line_map = {line.id: line for line in rfq.lines}
    decisions_sorted = sorted(run.decisions, key=lambda d: line_map[d.rfq_line_id].line_no)
    items: list[LineDecisionResponse] = []
    blocked = 0
    for dec in decisions_sorted:
        line = line_map[dec.rfq_line_id]
        if dec.route != "DRAFT":
            blocked += 1
        items.append(
            LineDecisionResponse(
                id=dec.id,
                rfq_line_id=dec.rfq_line_id,
                line_no=line.line_no,
                request_fr=line.request_fr,
                customer=rfq.customer.display_name,
                customer_id=rfq.customer_id,
                catalog_version=run.catalog_version.version_code,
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
                conflicts=list(dec.conflicts_json),
                missing_fields=list(dec.missing_fields_json),
            )
        )
    # Quotes can only be exported after explicit approval (Week 4).
    return MatchRunResponse(
        id=run.id,
        rfq_id=rfq.id,
        catalog_version=run.catalog_version.version_code,
        config_name=run.config_name,
        config_version=run.config_version,
        is_initial=run.is_initial,
        blocked_lines_count=blocked,
        can_export=False,
        created_at=run.created_at,
        decisions=items,
    )


def _load_rfq(session: Session, rfq_id: int) -> Rfq:
    stmt = (
        select(Rfq)
        .options(
            selectinload(Rfq.customer),
            selectinload(Rfq.catalog_version),
            selectinload(Rfq.lines),
            selectinload(Rfq.match_runs).selectinload(MatchRun.decisions),
            selectinload(Rfq.match_runs).selectinload(MatchRun.catalog_version),
        )
        .where(Rfq.id == rfq_id)
        .execution_options(populate_existing=True)
    )
    rfq = session.scalar(stmt)
    if rfq is None:
        raise NotFoundError(f"RFQ {rfq_id} not found.")
    return rfq


def _serialize_rfq(rfq: Rfq) -> RfqDetailResponse:
    latest = rfq.match_runs[-1] if rfq.match_runs else None
    return RfqDetailResponse(
        id=rfq.id,
        customer_id=rfq.customer_id,
        customer=rfq.customer.display_name,
        catalog_version=rfq.catalog_version.version_code,
        source=rfq.source,
        raw_text=rfq.raw_text,
        notes=rfq.notes,
        version=rfq.version,
        can_export=False,
        created_at=rfq.created_at,
        updated_at=rfq.updated_at,
        lines=[
            RfqLineResponse(id=line.id, line_no=line.line_no, request_fr=line.request_fr)
            for line in rfq.lines
        ],
        latest_run=_serialize_run(rfq, latest) if latest is not None else None,
    )


def create_rfq(session: Session, payload: CreateRfqRequest) -> RfqDetailResponse:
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
            RfqLine(rfq_id=rfq.id, line_no=idx, request_fr=text)
            for idx, text in enumerate(line_texts, start=1)
        ]
    )
    session.commit()
    return _serialize_rfq(_load_rfq(session, rfq.id))


def get_rfq(session: Session, rfq_id: int) -> RfqDetailResponse:
    return _serialize_rfq(_load_rfq(session, rfq_id))


def analyze_rfq(session: Session, rfq_id: int) -> MatchRunResponse:
    rfq = _load_rfq(session, rfq_id)

    outputs = []
    validation_errors: list[dict[str, Any]] = []
    for line in rfq.lines:
        try:
            out = match_text_line(
                session,
                customer_id=rfq.customer_id,
                request_fr=line.request_fr,
                line_no=line.line_no,
                catalog_version_id=rfq.catalog_version_id,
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
        raise BatchValidationError(
            "Invalid quantity detected in RFQ line(s).", validation_errors
        )

    prior_runs = (
        session.scalar(select(func.count(MatchRun.id)).where(MatchRun.rfq_id == rfq.id)) or 0
    )
    run = MatchRun(
        rfq_id=rfq.id,
        catalog_version_id=rfq.catalog_version_id,
        config_name=BASELINE_A_CONFIG_NAME,
        config_version=BASELINE_A_CONFIG_VERSION,
        is_initial=(prior_runs == 0),
    )
    session.add(run)
    session.flush()

    session.add_all(
        [
            LineDecision(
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
                conflicts_json=[c.model_dump() for c in out.conflicts],
                missing_fields_json=out.missing_fields,
            )
            for line, out in outputs
        ]
    )
    run_id = run.id
    session.commit()

    refreshed = _load_rfq(session, rfq.id)
    saved_run = next(r for r in refreshed.match_runs if r.id == run_id)
    return _serialize_run(refreshed, saved_run)
