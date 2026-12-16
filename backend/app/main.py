from fastapi import Depends, FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.routes import router as api_router
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.extraction.local_runtime import ModelRegistry


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()
    app = FastAPI(
        title=app_settings.app_name,
        version="2.0.0",
        description=(
            "Self-hosted French RFQ-to-ERP-SKU extraction, calibration, and quote approval API."
        ),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origin_list(),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )
    app.state.settings = app_settings
    app.state.ai_extractor = None
    app.state.model_registry = ModelRegistry(app_settings.model_bundle_dir or None)
    app.include_router(api_router)

    @app.get("/health", tags=["system"])
    def health_check(db: Session = Depends(get_db)) -> JSONResponse:
        registry: ModelRegistry = app.state.model_registry
        available_models = [m["config_name"] for m in registry.list_models() if m["available"]]
        payload = {
            "status": "ok",
            "database": "ok",
            "erp_mode": app_settings.erp_mode,
            "ai_mode": app_settings.ai_mode,
            "default_match_config": app_settings.default_match_config,
            "reranker_mode": app_settings.reranker_mode,
            "available_models": available_models,
        }
        try:
            db.execute(text("SELECT 1"))
            return JSONResponse(status_code=status.HTTP_200_OK, content=payload)
        except SQLAlchemyError:
            payload["status"] = "degraded"
            payload["database"] = "error"
            return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=payload)

    return app


app = create_app()
