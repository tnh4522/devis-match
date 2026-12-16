from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

MatchConfigName = Literal["baseline_a", "config_b", "config_c"]
AIMode = Literal["off", "mock", "gemini"]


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

    # Matching & external integrations (offline/mocked by default)
    default_match_config: MatchConfigName = "config_b"
    erp_mode: Literal["mock", "odoo"] = "mock"
    odoo_url: str = ""
    odoo_db: str = "odoo_sandbox"
    odoo_api_key: SecretStr = SecretStr("")
    odoo_timeout_seconds: float = 10.0
    ai_mode: AIMode = "off"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173"

    # Gemini structured extraction settings (never rotated across multiple keys)
    gemini_api_key: SecretStr = SecretStr("")
    gemini_api_key_1: SecretStr = SecretStr("")
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_seconds: float = 8.0
    gemini_max_retries: int = 1
    gemini_max_calls_per_run: int = 50
    gemini_max_cost_usd: float = 0.25

    def resolved_gemini_api_key(self) -> str:
        """Return a single configured Gemini API key without logging or rotating."""
        primary = self.gemini_api_key.get_secret_value().strip()
        if primary:
            return primary
        return self.gemini_api_key_1.get_secret_value().strip()

    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
