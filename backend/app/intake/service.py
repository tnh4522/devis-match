from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.catalog.repository import get_active_catalog_version, get_customer_by_id
from app.core.config import MatchConfigName, Settings, get_settings
from app.extraction.ai_extractor import build_ai_extractor
from app.extraction.ai_schemas import PROMPT_VERSION
from app.extraction.gemini_client import AIExtractor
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
    CONFIG_VERSIONS,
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
                rejected_candidates=list(dec.rejected_candidates_json or []),
                conflicts=list(dec.conflicts_json),
                missing_fields=list(dec.missing_fields_json),
                ai_suggestions=list(dec.ai_suggestions_json or []),
                ai_trace=dec.ai_trace_json,
                error_code=dec.error_code,
                error_message=dec.error_message,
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
        ai_mode=run.ai_mode,
        model_name=run.model_name,
        prompt_version=run.prompt_version,
        ai_calls_count=run.ai_calls_count,
        ai_real_calls_count=run.ai_real_calls_count,
        ai_errors_count=run.ai_errors_count,
        ai_input_tokens=run.ai_input_tokens,
        ai_output_tokens=run.ai_output_tokens,
        ai_total_tokens=run.ai_total_tokens,
        ai_estimated_cost_usd=run.ai_estimated_cost_usd,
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


def analyze_rfq(
    session: Session,
    rfq_id: int,
    *,
    config_name: MatchConfigName | None = None,
    settings: Settings | None = None,
    ai_extractor: AIExtractor | None = None,
) -> MatchRunResponse:
    app_settings = settings or get_settings()
    chosen_config: MatchConfigName = config_name or app_settings.default_match_config
    config_version = CONFIG_VERSIONS[chosen_config]

    extractor: AIExtractor | None = None
    effective_ai_mode = "off"
    if chosen_config == "config_c":
        if ai_extractor is not None:
            extractor = ai_extractor
            effective_ai_mode = "gemini" if ai_extractor.is_real else "mock"
        else:
            extractor = build_ai_extractor(app_settings)
            effective_ai_mode = (
                "gemini"
                if extractor.is_real
                else ("mock" if app_settings.ai_mode == "mock" else "off")
            )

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
                config_name=chosen_config,
                ai_extractor=extractor,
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

    ai_calls = 0
    ai_real_calls = 0
    ai_errors = 0
    ai_in_tok = 0
    ai_out_tok = 0
    ai_tot_tok = 0
    cost_sum = 0.0
    has_cost = False
    model_used: str | None = None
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
            ai_in_tok += int(trace.get("input_tokens") or 0)
            ai_out_tok += int(trace.get("output_tokens") or 0) + int(
                trace.get("thought_tokens") or 0
            )
            ai_tot_tok += int(trace.get("total_tokens") or 0)
            if trace.get("estimated_cost_usd") is not None:
                cost_sum += float(trace["estimated_cost_usd"])
                has_cost = True
            if trace.get("model"):
                model_used = str(trace["model"])

    prior_runs = (
        session.scalar(select(func.count(MatchRun.id)).where(MatchRun.rfq_id == rfq.id)) or 0
    )
    run = MatchRun(
        rfq_id=rfq.id,
        catalog_version_id=rfq.catalog_version_id,
        config_name=chosen_config,
        config_version=config_version,
        is_initial=(prior_runs == 0),
        ai_mode=effective_ai_mode,
        model_name=model_used,
        prompt_version=PROMPT_VERSION if chosen_config == "config_c" else None,
        ai_calls_count=ai_calls,
        ai_real_calls_count=ai_real_calls,
        ai_errors_count=ai_errors,
        ai_input_tokens=ai_in_tok,
        ai_output_tokens=ai_out_tok,
        ai_total_tokens=ai_tot_tok,
        ai_estimated_cost_usd=round(cost_sum, 8) if has_cost else None,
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
                rejected_candidates_json=[c.model_dump() for c in out.rejected_candidates],
                conflicts_json=[c.model_dump() for c in out.conflicts],
                missing_fields_json=out.missing_fields,
                ai_suggestions_json=out.ai_suggestions,
                ai_trace_json=out.ai_trace,
                error_code=out.error_code,
                error_message=out.error_message,
            )
            for line, out in outputs
        ]
    )
    run_id = run.id
    session.commit()

    refreshed = _load_rfq(session, rfq.id)
    saved_run = next(r for r in refreshed.match_runs if r.id == run_id)
    return _serialize_run(refreshed, saved_run)
