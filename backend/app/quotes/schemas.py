from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import MatchConfigName

ConsentStatus = Literal["NONE", "ACCEPTED", "REJECTED", "INVALIDATED"]


class LineOverridesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_ref: str | None = None
    head: Literal["CHC", "TH", "FHC"] | None = None
    thread_mm: int | None = None
    length_mm: int | None = None
    grade: Literal["A2", "A4"] | None = None
    requested: int | None = None

    @field_validator("thread_mm", "length_mm", "requested")
    @classmethod
    def _positive_if_set(cls, value: int | None) -> int | None:
        if value is not None and (isinstance(value, bool) or value <= 0):
            raise ValueError("Value must be a strictly positive integer.")
        return value


class LineReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=1000)
    overrides: LineOverridesInput | None = None
    forced_sku: str | None = None
    config_name: MatchConfigName | None = None

    @field_validator("reason")
    @classmethod
    def _non_blank_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("A review reason of at least 3 characters is required.")
        return cleaned


class PackConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    accepted: bool
    consented_qty: int | None = Field(default=None, ge=1)
    consent_source: str = Field(min_length=3, max_length=200)
    reason: str = Field(min_length=3, max_length=1000)

    @field_validator("consent_source", "reason")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Must be at least 3 non-whitespace characters.")
        return cleaned


class CreateQuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    notes: str | None = Field(default=None, max_length=2000)


class ApproveQuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    reason: str = Field(default="Approved for export.", min_length=3, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Approval reason must be at least 3 characters.")
        return cleaned


class CatalogDriftItem(BaseModel):
    line_no: int
    sku: str
    field: str
    snapshot_value: Any
    active_value: Any
    active_catalog_version: str


class QuoteLineResponse(BaseModel):
    id: int
    line_no: int
    rfq_line_id: int
    source_decision_id: int
    sku: str
    name_fr: str
    client_ref: str | None = None
    requested_qty: int
    pack_qty: int
    boxes: int
    delivered_qty: int
    price_cents_box: int
    total_cents: int
    currency: str = "EUR"
    pack_consent_event_id: int | None = None


class QuoteSummaryResponse(BaseModel):
    id: int
    quote_number: str
    version: int
    rfq_version: int
    status: str
    catalog_version_code: str
    total_boxes: int
    total_pieces: int
    total_cents: int
    currency: str = "EUR"
    created_by: str
    created_at: datetime
    approved_by: str | None = None
    approved_at: datetime | None = None
    can_export: bool


class QuoteDetailResponse(QuoteSummaryResponse):
    rfq_id: int
    customer_id: str
    customer_display_name: str
    notes: str | None = None
    catalog_drift: list[CatalogDriftItem] = Field(default_factory=list)
    export_block_reason: str | None = None
    lines: list[QuoteLineResponse] = Field(default_factory=list)


class ReviewEventResponse(BaseModel):
    id: int
    rfq_id: int
    rfq_line_id: int | None = None
    quote_id: int | None = None
    event_type: str
    actor: str
    actor_role: str
    reason: str
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    consent_source: str | None = None
    consented_qty: int | None = None
    consented_sku: str | None = None
    consented_price_cents_box: int | None = None
    consented_total_cents: int | None = None
    consented_line_version: int | None = None
    consented_catalog_version_id: int | None = None
    created_at: datetime
