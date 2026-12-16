from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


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

    erp_mode: Literal["mock", "odoo"] = "mock"
    ai_mode: Literal["off", "mock", "gemini"] = "off"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
