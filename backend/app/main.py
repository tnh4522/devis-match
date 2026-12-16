from fastapi import Depends, FastAPI, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.routes import router as api_router
from app.core.config import Settings, get_settings
from app.db.session import get_db


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()
    app = FastAPI(
        title=app_settings.app_name,
        version="0.4.0",
        description="French RFQ-to-ERP-SKU matching and quote approval API.",
    )
    app.state.settings = app_settings
    app.state.ai_extractor = None
    app.include_router(api_router)

    @app.get("/health", tags=["system"])
    def health_check(db: Session = Depends(get_db)) -> JSONResponse:
        try:
            db.execute(text("SELECT 1"))
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={
                    "status": "ok",
                    "database": "ok",
                    "erp_mode": app_settings.erp_mode,
                    "ai_mode": app_settings.ai_mode,
                },
            )
        except SQLAlchemyError:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "status": "degraded",
                    "database": "error",
                    "erp_mode": app_settings.erp_mode,
                    "ai_mode": app_settings.ai_mode,
                },
            )

    return app


app = create_app()
