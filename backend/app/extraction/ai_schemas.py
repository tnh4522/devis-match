from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PROMPT_VERSION = "extract_v1"

AICallStatus = Literal[
    "ok",
    "skipped",
    "disabled",
    "timeout",
    "rate_limited",
    "invalid_json",
    "schema_error",
    "api_error",
    "budget_exceeded",
]


class AIExtractionPayload(BaseModel):
    """Strict flat schema returned by an AI extractor for a single French RFQ line.

    Flat nullable fields avoid `$defs`/`$ref` complexity and reject any
    unexpected fields such as `sku`, `price`, `route`, or `customer`.
    """

    model_config = ConfigDict(extra="forbid")

    client_ref: str | None = Field(
        default=None, description="Customer-specific part reference code if explicitly present."
    )
    client_ref_quote: str | None = Field(
        default=None, description="Exact verbatim substring from the line supporting client_ref."
    )

    head: Literal["CHC", "TH", "FHC"] | None = Field(
        default=None,
        description=(
            "Head type code: CHC (tête cylindrique à six pans creux), "
            "TH (tête hexagonale), or FHC (tête fraisée à six pans creux)."
        ),
    )
    head_quote: str | None = Field(
        default=None, description="Exact verbatim substring from the line supporting head."
    )

    thread_mm: int | None = Field(
        default=None, description="Metric thread diameter in mm (e.g. 6 for M6)."
    )
    thread_mm_quote: str | None = Field(
        default=None, description="Exact verbatim substring from the line supporting thread_mm."
    )

    length_mm: int | None = Field(
        default=None, description="Screw length in mm (e.g. 20 for M6x20 or longueur 20 mm)."
    )
    length_mm_quote: str | None = Field(
        default=None, description="Exact verbatim substring from the line supporting length_mm."
    )

    grade: Literal["A2", "A4"] | None = Field(
        default=None,
        description="Stainless steel grade A2 or A4. Return null if only 'inox' is written.",
    )
    grade_quote: str | None = Field(
        default=None, description="Exact verbatim substring from the line supporting grade."
    )

    quantity: int | None = Field(
        default=None, description="Total requested quantity of pieces (integer) if stated."
    )
    quantity_quote: str | None = Field(
        default=None, description="Exact verbatim substring from the line supporting quantity."
    )

    unit: str | None = Field(
        default=None, description="Unit wording if stated (e.g. 'pièces', 'vis', 'boîtes')."
    )
    unit_quote: str | None = Field(
        default=None, description="Exact verbatim substring from the line supporting unit."
    )

    units_per_box: int | None = Field(
        default=None, description="Pieces per box if explicitly stated (e.g. 50 in 'boîtes de 50')."
    )
    units_per_box_quote: str | None = Field(
        default=None,
        description="Exact verbatim substring from the line supporting units_per_box.",
    )


class UnverifiedAISuggestion(BaseModel):
    field: str
    proposed_value: Any
    quote: str | None = None
    rejection_reason: str


class AIExtractionCallResult(BaseModel):
    status: AICallStatus
    payload: AIExtractionPayload | None = None
    model: str | None = None
    prompt_version: str = PROMPT_VERSION
    is_real_call: bool = False
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    thought_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float | None = None
    error_code: str | None = None
    error_message: str | None = None
