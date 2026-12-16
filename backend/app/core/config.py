from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

MatchConfigName = Literal[
    "baseline_regex",
    "ai_crf",
    "ai_bilstm_crf",
    "ai_camembert",
    "ai_camembert_calibrated",
    "baseline_a",
    "config_b",
    "config_c",
]
AIMode = Literal["off", "mock", "local"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_name: str = "DevisMatch"
    log_level: str = "INFO"

    database_url: str = (
        "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
    )
    catalog_data_dir: str = "/data/catalog"

    # Matching & external integrations (100% offline/local — zero external LLM APIs)
    default_match_config: MatchConfigName = "config_b"
    erp_mode: Literal["mock", "odoo"] = "mock"
    odoo_url: str = ""
    odoo_db: str = "odoo_sandbox"
    odoo_api_key: SecretStr = SecretStr("")
    odoo_timeout_seconds: float = 10.0
    ai_mode: AIMode = "off"
    model_bundle_dir: str = ""
    published_reports_dir: str = ""
    enable_email_intent_filter: bool = True
    reranker_mode: Literal["semantic", "rapidfuzz", "off"] = "rapidfuzz"
    ai_max_retries: int = 1
    ai_max_calls_per_run: int = 50
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173"

    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
