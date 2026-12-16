from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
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
    RfqDetailResponse,
)
from app.intake.service import (
    BatchValidationError,
    NotFoundError,
    analyze_rfq,
    create_rfq,
    get_rfq,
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
