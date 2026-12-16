from __future__ import annotations

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.catalog.repository import list_customers
from app.core.auth import (
    Actor,
    require_approver_actor,
    require_sales_actor,
    require_viewer_actor,
)
from app.core.config import MatchConfigName
from app.db.session import get_db
from app.intake.schemas import (
    AnalyzeRfqRequest,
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
def post_rfq(payload: CreateRfqRequest, db: Session = Depends(get_db)) -> RfqDetailResponse:
    try:
        return create_rfq(db, payload)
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
    try:
        return analyze_rfq(
            db,
            rfq_id,
            config_name=chosen,
            refresh_catalog=do_refresh,
            settings=app_settings,
            ai_extractor=extractor,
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
    try:
        return review_line(
            db,
            line_id,
            payload,
            actor,
            settings=app_settings,
            ai_extractor=extractor,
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
