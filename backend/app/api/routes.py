from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy.orm import Session

from app.catalog.repository import list_customers
from app.core.auth import (
    Actor,
    require_approver_actor,
    require_sales_actor,
    require_viewer_actor,
)
from app.core.config import MatchConfigName, get_settings
from app.db.session import get_db
from app.extraction.local_runtime import ModelRegistry
from app.intake.schemas import (
    AnalyzeRfqRequest,
    ClassifyEmailRequest,
    CompareExtractRequest,
    CreateRfqRequest,
    CustomerResponse,
    MatchRunResponse,
    ProductSummaryResponse,
    RfqDetailResponse,
    RfqListItemResponse,
    XlsxPreviewLineResponse,
    XlsxPreviewResponse,
)
from app.intake.service import (
    BatchValidationError,
    NotFoundError,
    analyze_rfq,
    create_rfq,
    create_rfq_from_xlsx_lines,
    get_rfq,
    list_active_products,
    list_rfqs,
)
from app.intake.xlsx_import import (
    MAX_XLSX_BYTES,
    XlsxValidationError,
    build_rfq_template_xlsx,
    parse_rfq_xlsx,
)
from app.integrations.base import ErpNotConfiguredError
from app.integrations.schemas import CreateErpExportRequest, ErpExportResponse
from app.integrations.service import (
    ErpExportError,
    create_erp_export,
    list_quote_erp_exports,
    reconcile_erp_export,
)
from app.quotes.exporter import build_quote_xlsx
from app.quotes.schemas import (
    ApproveQuoteRequest,
    CreateQuoteRequest,
    LineReviewRequest,
    PackConsentRequest,
    QuoteDetailResponse,
    ReviewEventResponse,
)
from app.quotes.service import (
    ConflictError,
    ForbiddenError,
    approve_quote,
    create_quote_snapshot,
    get_quote_detail,
    list_rfq_events,
    load_exportable_quote,
    record_pack_consent,
    review_line,
)

router = APIRouter()


def _conflict_response(exc: ConflictError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": str(exc), "code": exc.code, **exc.details},
    )


@router.get("/customers", response_model=list[CustomerResponse], tags=["catalog"])
def get_customers(db: Session = Depends(get_db)) -> list[CustomerResponse]:
    return [CustomerResponse(id=c.id, display_name=c.display_name) for c in list_customers(db)]


@router.get("/products", response_model=list[ProductSummaryResponse], tags=["catalog"])
def get_products(
    q: str | None = None,
    db: Session = Depends(get_db),
) -> list[ProductSummaryResponse]:
    return list_active_products(db, query=q)


@router.get("/rfqs", response_model=list[RfqListItemResponse], tags=["rfqs"])
def get_rfqs(limit: int = 50, db: Session = Depends(get_db)) -> list[RfqListItemResponse]:
    bounded = max(1, min(limit, 100))
    return list_rfqs(db, limit=bounded)


@router.get("/rfqs/xlsx-template", tags=["rfqs"])
def get_rfq_xlsx_template() -> Response:
    data = build_rfq_template_xlsx()
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="devismatch-rfq-template.xlsx"'},
    )


@router.post(
    "/rfqs/import-xlsx",
    response_model=RfqDetailResponse | XlsxPreviewResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["rfqs"],
)
async def post_import_rfq_xlsx(
    customer_id: str = Form(min_length=1, max_length=64),
    notes: str | None = Form(default=None),
    dry_run: bool = Form(default=False),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> RfqDetailResponse | XlsxPreviewResponse | JSONResponse:
    filename = file.filename or "upload.xlsx"
    content = await file.read(MAX_XLSX_BYTES + 1)
    try:
        parsed = parse_rfq_xlsx(content, filename=filename)
    except XlsxValidationError as exc:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": str(exc), "code": "XLSX_VALIDATION_ERROR", "errors": exc.errors},
        )

    if dry_run:
        preview = XlsxPreviewResponse(
            dry_run=True,
            filename=filename,
            lines_count=len(parsed),
            lines=[
                XlsxPreviewLineResponse(
                    line_no=item.line_no,
                    request_fr=item.request_fr,
                    excel_row=item.excel_row,
                )
                for item in parsed
            ],
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=preview.model_dump(mode="json"))

    try:
        return create_rfq_from_xlsx_lines(
            db,
            customer_id=customer_id.strip(),
            parsed_lines=parsed,
            notes=notes.strip() if notes and notes.strip() else None,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc


@router.post(
    "/rfqs",
    response_model=RfqDetailResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["rfqs"],
)
def post_rfq(
    payload: CreateRfqRequest, request: Request, db: Session = Depends(get_db)
) -> RfqDetailResponse:
    registry = getattr(request.app.state, "model_registry", None)
    try:
        return create_rfq(db, payload, model_registry=registry)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.get("/rfqs/{rfq_id}", response_model=RfqDetailResponse, tags=["rfqs"])
def get_rfq_by_id(rfq_id: int, db: Session = Depends(get_db)) -> RfqDetailResponse:
    try:
        return get_rfq(db, rfq_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get(
    "/rfqs/{rfq_id}/events",
    response_model=list[ReviewEventResponse],
    tags=["rfqs"],
)
def get_rfq_events(rfq_id: int, db: Session = Depends(get_db)) -> list[ReviewEventResponse]:
    try:
        return list_rfq_events(db, rfq_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/rfqs/{rfq_id}/analyze",
    response_model=MatchRunResponse,
    tags=["rfqs"],
)
def post_analyze_rfq(
    rfq_id: int,
    request: Request,
    config_name: MatchConfigName | None = None,
    refresh_catalog: bool = False,
    payload: AnalyzeRfqRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> MatchRunResponse | JSONResponse:
    chosen = (payload.config_name if payload is not None else None) or config_name
    do_refresh = (payload.refresh_catalog if payload is not None else False) or refresh_catalog
    app_settings = getattr(request.app.state, "settings", None)
    extractor = getattr(request.app.state, "ai_extractor", None)
    registry = getattr(request.app.state, "model_registry", None)
    try:
        return analyze_rfq(
            db,
            rfq_id,
            config_name=chosen,
            refresh_catalog=do_refresh,
            settings=app_settings,
            ai_extractor=extractor,
            model_registry=registry,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except BatchValidationError as exc:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": str(exc), "errors": exc.errors},
        )


@router.post(
    "/lines/{line_id}/reviews",
    response_model=RfqDetailResponse,
    tags=["reviews"],
)
def post_line_review(
    line_id: int,
    payload: LineReviewRequest,
    request: Request,
    actor: Actor = Depends(require_sales_actor),
    db: Session = Depends(get_db),
) -> RfqDetailResponse | JSONResponse:
    app_settings = getattr(request.app.state, "settings", None)
    extractor = getattr(request.app.state, "ai_extractor", None)
    registry = getattr(request.app.state, "model_registry", None)
    try:
        return review_line(
            db,
            line_id,
            payload,
            actor,
            settings=app_settings,
            ai_extractor=extractor,
            model_registry=registry,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictError as exc:
        return _conflict_response(exc)
    except BatchValidationError as exc:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": str(exc), "errors": exc.errors},
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post(
    "/lines/{line_id}/pack-consents",
    response_model=RfqDetailResponse,
    tags=["reviews"],
)
def post_pack_consent(
    line_id: int,
    payload: PackConsentRequest,
    actor: Actor = Depends(require_sales_actor),
    db: Session = Depends(get_db),
) -> RfqDetailResponse | JSONResponse:
    try:
        return record_pack_consent(db, line_id, payload, actor)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictError as exc:
        return _conflict_response(exc)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post(
    "/rfqs/{rfq_id}/quotes",
    response_model=QuoteDetailResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["quotes"],
)
def post_create_quote(
    rfq_id: int,
    payload: CreateQuoteRequest,
    actor: Actor = Depends(require_sales_actor),
    db: Session = Depends(get_db),
) -> QuoteDetailResponse | JSONResponse:
    try:
        return create_quote_snapshot(db, rfq_id, payload, actor)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictError as exc:
        return _conflict_response(exc)
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc


@router.get(
    "/quotes/{quote_id}",
    response_model=QuoteDetailResponse,
    tags=["quotes"],
)
def get_quote(quote_id: int, db: Session = Depends(get_db)) -> QuoteDetailResponse:
    try:
        return get_quote_detail(db, quote_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/quotes/{quote_id}/approve",
    response_model=QuoteDetailResponse,
    tags=["quotes"],
)
def post_approve_quote(
    quote_id: int,
    payload: ApproveQuoteRequest,
    actor: Actor = Depends(require_approver_actor),
    db: Session = Depends(get_db),
) -> QuoteDetailResponse | JSONResponse:
    try:
        return approve_quote(db, quote_id, payload, actor)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        return _conflict_response(exc)


@router.get("/quotes/{quote_id}/xlsx", tags=["quotes"])
def get_quote_xlsx(
    quote_id: int,
    _actor: Actor = Depends(require_viewer_actor),
    db: Session = Depends(get_db),
) -> Response:
    try:
        quote = load_exportable_quote(db, quote_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictError as exc:
        return _conflict_response(exc)

    xlsx_bytes = build_quote_xlsx(quote)
    filename = f"{quote.quote_number}.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/quotes/{quote_id}/erp-exports",
    response_model=list[ErpExportResponse],
    tags=["erp"],
)
def get_quote_erp_exports(
    quote_id: int,
    _actor: Actor = Depends(require_viewer_actor),
    db: Session = Depends(get_db),
) -> list[ErpExportResponse]:
    try:
        return list_quote_erp_exports(db, quote_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/quotes/{quote_id}/erp-exports",
    response_model=ErpExportResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["erp"],
)
def post_create_erp_export(
    quote_id: int,
    request: Request,
    payload: CreateErpExportRequest | None = Body(default=None),
    actor: Actor = Depends(require_viewer_actor),
    db: Session = Depends(get_db),
) -> JSONResponse:
    req = payload or CreateErpExportRequest()
    app_settings = getattr(request.app.state, "settings", None)
    erp_adapter = getattr(request.app.state, "erp_adapter", None)
    try:
        result = create_erp_export(
            db,
            quote_id,
            req,
            actor,
            settings=app_settings,
            adapter=erp_adapter,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictError as exc:
        return _conflict_response(exc)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except ErpNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except ErpExportError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": str(exc),
                "code": exc.code,
                "export": exc.export.model_dump(mode="json") if exc.export else None,
            },
        )

    code = status.HTTP_200_OK if result.replayed else status.HTTP_201_CREATED
    return JSONResponse(status_code=code, content=result.model_dump(mode="json"))


@router.post(
    "/erp-exports/{export_id}/reconcile",
    response_model=ErpExportResponse,
    tags=["erp"],
)
def post_reconcile_erp_export(
    export_id: int,
    request: Request,
    _actor: Actor = Depends(require_viewer_actor),
    db: Session = Depends(get_db),
) -> ErpExportResponse | JSONResponse:
    app_settings = getattr(request.app.state, "settings", None)
    erp_adapter = getattr(request.app.state, "erp_adapter", None)
    try:
        return reconcile_erp_export(db, export_id, settings=app_settings, adapter=erp_adapter)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictError as exc:
        return _conflict_response(exc)
    except ErpNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except ErpExportError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": str(exc),
                "code": exc.code,
                "export": exc.export.model_dump(mode="json") if exc.export else None,
            },
        )


_SAFE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_SAFE_ASSET_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}\.(?:png|svg)$")
_V2_COMPARE_DEFAULT: tuple[MatchConfigName, ...] = (
    "baseline_regex",
    "ai_crf",
    "ai_bilstm_crf",
    "ai_camembert",
    "ai_camembert_calibrated",
)


def _resolve_registry(request: Request) -> ModelRegistry:
    reg = getattr(request.app.state, "model_registry", None)
    if reg is None:
        settings = getattr(request.app.state, "settings", None) or get_settings()
        reg = ModelRegistry(settings.model_bundle_dir or None)
        request.app.state.model_registry = reg
    return reg


def _resolve_published_reports_dir(request: Request) -> Path | None:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    if settings.published_reports_dir:
        p = Path(settings.published_reports_dir).resolve()
        return p if p.is_dir() else None
    fallback = Path(__file__).resolve().parents[3] / "reports" / "published"
    return fallback if fallback.is_dir() else None


@router.get("/models", tags=["ai"])
def list_local_models(request: Request) -> dict[str, Any]:
    reg = _resolve_registry(request)
    settings = getattr(request.app.state, "settings", None) or get_settings()
    return {
        "ai_mode": settings.ai_mode,
        "default_match_config": settings.default_match_config,
        "reranker_mode": settings.reranker_mode,
        "intent_classifier_available": reg.get_intent_classifier() is not None,
        "semantic_reranker_available": reg.get_reranker() is not None,
        "models": reg.list_models(),
    }


@router.post("/extract/compare", tags=["ai"])
def post_compare_extractors(
    payload: CompareExtractRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Run multiple self-hosted extractors side-by-side on one French RFQ line (no DB writes)."""
    from app.matching.engine import match_text_line

    reg = _resolve_registry(request)
    chosen: list[MatchConfigName] = payload.models or list(_V2_COMPARE_DEFAULT)
    results: list[dict[str, Any]] = []
    for cfg_name in chosen:
        ext = reg.get_extractor(cfg_name)
        if ext is None:
            results.append(
                {
                    "config_name": cfg_name,
                    "available": False,
                    "error": f"Model bundle for {cfg_name!r} is not installed.",
                }
            )
            continue
        out = ext.extract(payload.text)
        ex = out.extraction
        slots = {
            "client_ref": ex.client_ref.value if ex.client_ref else None,
            "head": ex.head.value if ex.head else None,
            "thread_mm": ex.thread_mm.value if ex.thread_mm else None,
            "length_mm": ex.length_mm.value if ex.length_mm else None,
            "grade": ex.grade.value if ex.grade else None,
            "requested": ex.requested.value if ex.requested else None,
            "boxes_requested": ex.boxes_requested.value if ex.boxes_requested else None,
            "units_per_box": ex.units_per_box.value if ex.units_per_box else None,
            "unit": ex.unit.value if ex.unit else None,
        }
        route_preview = None
        if payload.customer_id:
            try:
                m_out = match_text_line(
                    db,
                    customer_id=payload.customer_id,
                    request_fr=payload.text,
                    config_name=cfg_name,
                    line_extractor=ext,
                )
                route_preview = {
                    "route": m_out.route,
                    "reason_code": m_out.reason_code,
                    "sku": m_out.sku,
                    "proposed": m_out.proposed,
                    "total_cents": m_out.total_cents,
                }
            except Exception as exc:
                route_preview = {"route": "ERROR", "reason_code": str(exc)[:120]}

        results.append(
            {
                "config_name": cfg_name,
                "model_name": ext.model_name,
                "model_family": ext.model_family,
                "calibration_version": ext.calibration_version,
                "available": True,
                "latency_ms": out.trace.get("latency_ms"),
                "slots": slots,
                "evidence": ex.evidence_list(),
                "negated_spans": ex.negated_spans,
                "ambiguous_material_spans": ex.ambiguous_material_spans,
                "suggestions": out.suggestions,
                "abstained_fields": out.trace.get("abstained_fields", []),
                "raw_spans": out.trace.get("raw_spans", []),
                "has_conflict": bool(
                    ex.conflicting_heads
                    or ex.conflicting_threads
                    or ex.conflicting_lengths
                    or ex.conflicting_grades
                    or ex.extra_client_refs
                ),
                "has_unit_conflict": ex.unit_conflict,
                "has_ambiguous_box": ex.ambiguous_box_unit,
                "stainless_mentioned": ex.stainless_mentioned,
                "route_preview": route_preview,
            }
        )
    return {"text": payload.text, "results": results}


@router.post("/extract/classify-email", tags=["ai"])
def post_classify_email(payload: ClassifyEmailRequest, request: Request) -> dict[str, Any]:
    """Preview Stage 1 per-line intent classification for a raw pasted French email."""
    from app.intake.splitter import split_raw_text

    lines = split_raw_text(payload.raw_text)
    reg = _resolve_registry(request)
    clf = reg.get_intent_classifier()
    if clf is None:
        return {
            "classifier": "naive_fallback",
            "latency_ms": 0.0,
            "lines": [
                {"line_no": i, "text": txt, "intent": "ITEM_LINE", "confidence": None}
                for i, txt in enumerate(lines, start=1)
            ],
        }
    classified, ms = clf.classify(lines)
    return {
        "classifier": str(clf.manifest.get("model_name", "intent_tfidf_lr")),
        "latency_ms": ms,
        "lines": [
            {"line_no": i, "text": txt, "intent": lbl, "confidence": conf}
            for i, (txt, (lbl, conf)) in enumerate(zip(lines, classified, strict=True), start=1)
        ],
    }


@router.get("/rfqs/{rfq_id}/extraction-report", tags=["reports"])
def get_rfq_extraction_report(
    rfq_id: int,
    format: str = "json",
    db: Session = Depends(get_db),
) -> Response:
    """Export per-line extraction spans, calibrated confidences, and abstentions for an RFQ."""
    if format not in ("json", "csv"):
        raise HTTPException(status_code=422, detail="format must be 'json' or 'csv'.")
    try:
        rfq = get_rfq(db, rfq_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    rows: list[dict[str, Any]] = []
    for ln in rfq.lines:
        dec = ln.effective_decision
        trace = (dec.ai_trace or {}) if dec else {}
        if dec is None:
            rows.append(
                {
                    "line_no": ln.line_no,
                    "line_intent": ln.line_intent,
                    "intent_confidence": ln.intent_confidence,
                    "request_fr": ln.request_fr,
                    "route": "SKIPPED" if ln.line_intent != "ITEM_LINE" else "NOT_ANALYZED",
                    "model": None,
                    "latency_ms": None,
                    "field": None,
                    "value": None,
                    "source_text": None,
                    "start": None,
                    "end": None,
                    "method": None,
                    "confidence": None,
                    "status": "skipped",
                }
            )
            continue
        for ev in dec.evidence:
            rows.append(
                {
                    "line_no": ln.line_no,
                    "line_intent": ln.line_intent,
                    "intent_confidence": ln.intent_confidence,
                    "request_fr": ln.request_fr,
                    "route": dec.route,
                    "model": trace.get("model"),
                    "latency_ms": trace.get("latency_ms"),
                    "field": ev.get("field"),
                    "value": ev.get("value"),
                    "source_text": ev.get("source_text"),
                    "start": ev.get("start"),
                    "end": ev.get("end"),
                    "method": ev.get("method"),
                    "confidence": ev.get("confidence"),
                    "status": "accepted",
                }
            )
        for sg in dec.ai_suggestions:
            rows.append(
                {
                    "line_no": ln.line_no,
                    "line_intent": ln.line_intent,
                    "intent_confidence": ln.intent_confidence,
                    "request_fr": ln.request_fr,
                    "route": dec.route,
                    "model": trace.get("model"),
                    "latency_ms": trace.get("latency_ms"),
                    "field": sg.get("field"),
                    "value": sg.get("proposed_value"),
                    "source_text": sg.get("quote"),
                    "start": sg.get("start"),
                    "end": sg.get("end"),
                    "method": trace.get("model_family"),
                    "confidence": sg.get("confidence"),
                    "status": f"abstained:{sg.get('rejection_reason', 'unverified')}",
                }
            )

    if format == "csv":
        buf = io.StringIO()
        cols = [
            "line_no",
            "line_intent",
            "intent_confidence",
            "route",
            "model",
            "latency_ms",
            "field",
            "value",
            "source_text",
            "start",
            "end",
            "method",
            "confidence",
            "status",
            "request_fr",
        ]
        writer = csv.DictWriter(buf, fieldnames=cols)
        writer.writeheader()
        writer.writerows(rows)
        return Response(
            content=buf.getvalue().encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="rfq-{rfq_id}-extraction-report.csv"'
            },
        )

    payload = {
        "rfq_id": rfq.id,
        "customer_id": rfq.customer_id,
        "customer": rfq.customer,
        "catalog_version": rfq.catalog_version,
        "latest_run": rfq.latest_run.model_dump(mode="json") if rfq.latest_run else None,
        "rows": rows,
    }
    return JSONResponse(content=payload)


@router.get("/reports/benchmarks", tags=["reports"])
def list_benchmark_reports(request: Request) -> dict[str, Any]:
    """List sanitized aggregate benchmark reports published under `reports/published/`."""
    pub_dir = _resolve_published_reports_dir(request)
    if pub_dir is None:
        return {"runs": []}
    runs: list[dict[str, Any]] = []
    for sub in sorted(pub_dir.iterdir(), reverse=True):
        summary_p = sub / "summary.json"
        if not sub.is_dir() or not summary_p.is_file() or not _SAFE_RUN_ID_RE.match(sub.name):
            continue
        data = json.loads(summary_p.read_text(encoding="utf-8"))
        runs.append(
            {
                "run_id": data.get("run_id", sub.name),
                "generated_at_utc": data.get("generated_at_utc"),
                "git": data.get("git"),
                "models": data.get("models", []),
                "splits": list((data.get("splits") or {}).keys()),
                "has_markdown": (sub / "extraction_report.md").is_file(),
                "has_html": (sub / "extraction_report.html").is_file(),
            }
        )
    return {"runs": runs}


@router.get("/reports/benchmarks/{run_id}", tags=["reports"])
def get_benchmark_report(run_id: str, request: Request) -> JSONResponse:
    if not _SAFE_RUN_ID_RE.match(run_id):
        raise HTTPException(status_code=400, detail="Invalid run_id.")
    pub_dir = _resolve_published_reports_dir(request)
    if pub_dir is None:
        raise HTTPException(status_code=404, detail="No published reports available.")
    summary_p = (pub_dir / run_id / "summary.json").resolve()
    if not str(summary_p).startswith(str(pub_dir)) or not summary_p.is_file():
        raise HTTPException(status_code=404, detail=f"Benchmark report {run_id!r} not found.")
    return JSONResponse(content=json.loads(summary_p.read_text(encoding="utf-8")))


@router.get("/reports/benchmarks/{run_id}/download/{fmt}", tags=["reports"])
def download_benchmark_report(run_id: str, fmt: str, request: Request) -> Response:
    if not _SAFE_RUN_ID_RE.match(run_id) or fmt not in ("md", "html"):
        raise HTTPException(status_code=400, detail="Invalid run_id or format.")
    pub_dir = _resolve_published_reports_dir(request)
    if pub_dir is None:
        raise HTTPException(status_code=404, detail="No published reports available.")
    fname = f"extraction_report.{fmt}"
    fpath = (pub_dir / run_id / fname).resolve()
    if not str(fpath).startswith(str(pub_dir)) or not fpath.is_file():
        raise HTTPException(status_code=404, detail="Report file not found.")
    media = "text/markdown; charset=utf-8" if fmt == "md" else "text/html; charset=utf-8"
    return Response(
        content=fpath.read_bytes(),
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{run_id}-{fname}"'},
    )


@router.get("/reports/benchmarks/{run_id}/assets/{filename}", tags=["reports"])
def get_benchmark_asset(run_id: str, filename: str, request: Request) -> FileResponse:
    if not _SAFE_RUN_ID_RE.match(run_id) or not _SAFE_ASSET_RE.match(filename):
        raise HTTPException(status_code=400, detail="Invalid asset path.")
    pub_dir = _resolve_published_reports_dir(request)
    if pub_dir is None:
        raise HTTPException(status_code=404, detail="No published reports available.")
    fpath = (pub_dir / run_id / "assets" / filename).resolve()
    if not str(fpath).startswith(str(pub_dir)) or not fpath.is_file():
        raise HTTPException(status_code=404, detail="Asset not found.")
    media = "image/png" if filename.endswith(".png") else "image/svg+xml"
    return FileResponse(fpath, media_type=media)
