from __future__ import annotations

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")

ExtractionMethod = Literal[
    "regex",
    "dictionary",
    "computed_from_boxes",
    "crf",
    "bilstm_crf",
    "transformer_mtl",
    "ai_verified",
    "manual_override",
]


class ExtractedField(BaseModel, Generic[T]):
    value: T
    source_text: str
    start: int
    end: int
    method: ExtractionMethod
    confidence: float | None = None


class InvalidQuantity(BaseModel):
    raw_value: int
    source_text: str
    start: int
    end: int
    reason: str


class ExtractionResult(BaseModel):
    original_text: str
    normalized_text: str

    client_ref: ExtractedField[str] | None = None
    extra_client_refs: list[ExtractedField[str]] = Field(default_factory=list)

    head: ExtractedField[str] | None = None
    conflicting_heads: list[ExtractedField[str]] = Field(default_factory=list)

    thread_mm: ExtractedField[int] | None = None
    conflicting_threads: list[ExtractedField[int]] = Field(default_factory=list)

    length_mm: ExtractedField[int] | None = None
    conflicting_lengths: list[ExtractedField[int]] = Field(default_factory=list)

    grade: ExtractedField[str] | None = None
    conflicting_grades: list[ExtractedField[str]] = Field(default_factory=list)
    stainless_mentioned: bool = False

    requested: ExtractedField[int] | None = None
    boxes_requested: ExtractedField[int] | None = None
    units_per_box: ExtractedField[int] | None = None
    unit: ExtractedField[str] | None = None

    unit_conflict: bool = False
    unit_conflict_detail: str | None = None
    ambiguous_box_unit: bool = False
    invalid_quantities: list[InvalidQuantity] = Field(default_factory=list)

    unparsed_numeric_tokens: list[dict[str, Any]] = Field(default_factory=list)
    unparsed_tokens: list[str] = Field(default_factory=list)
    negated_spans: list[dict[str, Any]] = Field(default_factory=list)
    ambiguous_material_spans: list[dict[str, Any]] = Field(default_factory=list)

    def evidence_list(self) -> list[dict[str, Any]]:
        """Serialize extracted fields with verbatim source spans for audit & UI."""
        items: list[dict[str, Any]] = []
        for field_name in (
            "client_ref",
            "head",
            "thread_mm",
            "length_mm",
            "grade",
            "requested",
            "boxes_requested",
            "units_per_box",
            "unit",
        ):
            field: ExtractedField[Any] | None = getattr(self, field_name)
            if field is not None:
                entry: dict[str, Any] = {
                    "field": field_name,
                    "value": field.value,
                    "source_text": field.source_text,
                    "start": field.start,
                    "end": field.end,
                    "method": field.method,
                }
                if field.confidence is not None:
                    entry["confidence"] = round(float(field.confidence), 6)
                items.append(entry)
        return items
