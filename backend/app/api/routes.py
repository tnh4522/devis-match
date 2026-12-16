from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.catalog.repository import list_customers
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

router = APIRouter()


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


@router.post(
    "/rfqs/{rfq_id}/analyze",
    response_model=MatchRunResponse,
    tags=["rfqs"],
)
def post_analyze_rfq(
    rfq_id: int,
    request: Request,
    config_name: MatchConfigName | None = None,
    payload: AnalyzeRfqRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> MatchRunResponse | JSONResponse:
    chosen = (payload.config_name if payload is not None else None) or config_name
    app_settings = getattr(request.app.state, "settings", None)
    extractor = getattr(request.app.state, "ai_extractor", None)
    try:
        return analyze_rfq(
            db,
            rfq_id,
            config_name=chosen,
            settings=app_settings,
            ai_extractor=extractor,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except BatchValidationError as exc:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": str(exc), "errors": exc.errors},
        )
