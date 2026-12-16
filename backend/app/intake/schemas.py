from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.config import MatchConfigName
from app.intake.splitter import MAX_DEMO_LINES
from app.quotes.schemas import ConsentStatus, QuoteSummaryResponse


class AnalyzeRfqRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config_name: MatchConfigName | None = None
    refresh_catalog: bool = False


class CustomerResponse(BaseModel):
    id: str
    display_name: str


class ProductSummaryResponse(BaseModel):
    sku: str
    name_fr: str
    head: str
    thread_mm: int
    length_mm: int
    grade: str
    pack_qty: int
    price_cents_box: int
    currency: str = "EUR"


class XlsxPreviewLineResponse(BaseModel):
    line_no: int
    request_fr: str
    excel_row: int


class XlsxPreviewResponse(BaseModel):
    dry_run: bool = True
    filename: str
    lines_count: int
    lines: list[XlsxPreviewLineResponse]


class RfqListItemResponse(BaseModel):
    id: int
    customer_id: str
    customer: str
    catalog_version: str
    source: str
    version: int
    lines_count: int
    blocked_lines_count: int
    ready_for_quote: bool
    can_export: bool
    latest_quote_status: str | None = None
    created_at: datetime


class CreateRfqRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: str = Field(min_length=1, max_length=64)
    raw_text: str | None = None
    lines: list[str] | None = None
    source: Literal["text", "xlsx", "api"] = "text"
    notes: str | None = None
    smart_email_parsing: bool = False

    @model_validator(mode="after")
    def _validate_input_mode(self) -> CreateRfqRequest:
        has_raw = self.raw_text is not None
        has_lines = self.lines is not None
        if has_raw == has_lines:
            raise ValueError("Provide exactly one of 'raw_text' or 'lines'.")
        if self.raw_text is not None and not self.raw_text.strip():
            raise ValueError("'raw_text' must not be blank.")
        if self.lines is not None:
            if not self.lines:
                raise ValueError("'lines' must contain at least one line.")
            if len(self.lines) > MAX_DEMO_LINES:
                raise ValueError(
                    f"'lines' exceeds maximum of {MAX_DEMO_LINES} lines (got {len(self.lines)})."
                )
            for idx, line in enumerate(self.lines, start=1):
                if not line or not line.strip():
                    raise ValueError(f"Line {idx} must not be blank.")
        return self


class RfqLineResponse(BaseModel):
    id: int
    line_no: int
    request_fr: str
    line_intent: str = "ITEM_LINE"
    intent_confidence: float | None = None
    version: int = 1
    overrides: dict[str, Any] | None = None
    consent_status: ConsentStatus = "NONE"
    consented_qty: int | None = None
    consent_source: str | None = None
    ready_for_quote: bool = False
    effective_decision: LineDecisionResponse | None = None


class LineDecisionResponse(BaseModel):
    id: int
    rfq_line_id: int
    line_no: int
    request_fr: str
    customer: str
    customer_id: str
    catalog_version: str
    route: str
    reason_code: str
    client_ref: str | None = None
    sku: str | None = None
    requested: int | None = None
    pack_qty: int | None = None
    boxes: int | None = None
    proposed: int | None = None
    extra: int | None = None
    price_cents_box: int | None = None
    total_cents: int | None = None
    currency: str = "EUR"
    approval_required: bool = True
    can_export: bool = False
    clarification_question_fr: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    rejected_candidates: list[dict[str, Any]] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    ai_suggestions: list[dict[str, Any]] = Field(default_factory=list)
    ai_trace: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None


class MatchRunResponse(BaseModel):
    id: int
    rfq_id: int
    catalog_version: str
    config_name: str
    config_version: str
    is_initial: bool
    ai_mode: str = "off"
    model_name: str | None = None
    model_family: str | None = None
    model_artifact_sha256: str | None = None
    calibration_version: str | None = None
    prompt_version: str | None = None
    ai_calls_count: int = 0
    ai_real_calls_count: int = 0
    ai_errors_count: int = 0
    total_inference_ms: float | None = None
    abstained_fields_count: int = 0
    blocked_lines_count: int
    can_export: bool
    created_at: datetime
    decisions: list[LineDecisionResponse]


class RfqDetailResponse(BaseModel):
    id: int
    customer_id: str
    customer: str
    catalog_version: str
    source: str
    raw_text: str
    notes: str | None = None
    version: int
    blocked_lines_count: int = 0
    ready_for_quote: bool = False
    can_export: bool
    created_at: datetime
    updated_at: datetime
    lines: list[RfqLineResponse]
    latest_run: MatchRunResponse | None = None
    quotes: list[QuoteSummaryResponse] = Field(default_factory=list)


class CompareExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    models: list[MatchConfigName] | None = None
    customer_id: str | None = None


class ClassifyEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw_text: str = Field(min_length=1, max_length=20000)
