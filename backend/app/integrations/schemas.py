from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.integrations.base import MockSimulateMode

ErpExportStatus = Literal["PENDING", "SUCCEEDED", "FAILED", "UNKNOWN"]
ErpTarget = Literal["mock_erp", "odoo"]


class CreateErpExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str | None = Field(default=None, min_length=3, max_length=128)
    external_reference: str | None = Field(default=None, min_length=1, max_length=128)
    simulate: MockSimulateMode | None = None

    @field_validator("idempotency_key", "external_reference")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Value must not be blank.")
        return cleaned


class ErpExportResponse(BaseModel):
    id: int
    quote_id: int
    quote_version: int
    target: ErpTarget
    idempotency_key: str
    payload_hash: str
    payload: dict[str, Any]
    status: ErpExportStatus
    remote_id: str | None = None
    remote_state: str | None = None
    remote_snapshot: dict[str, Any] | None = None
    reconciled_at: datetime | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_by: str
    created_at: datetime
    updated_at: datetime
    replayed: bool = False
