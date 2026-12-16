"""Unified prediction contract shared across M0–M4 and the evaluation harness."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ml.schema import EntitySpan, empty_canonical_slots


@dataclass
class PredictionRecord:
    """Standardized output of any extraction model for a single French RFQ line."""

    text: str
    spans: list[EntitySpan] = field(default_factory=list)
    slots: dict[str, Any] = field(default_factory=empty_canonical_slots)
    confidences: dict[str, float] = field(default_factory=dict)
    abstained: list[dict[str, Any]] = field(default_factory=list)
    has_stainless_ambig: bool = False
    has_conflict: bool = False
    has_unit_conflict: bool = False
    has_ambiguous_box: bool = False
    has_negation: bool = False
    latency_ms: float = 0.0
    id: str = ""
    # Optional un-thresholded slots so risk-coverage sweeps can evaluate every model cleanly.
    raw_slots: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "spans": [s.to_dict() for s in self.spans],
            "slots": self.slots,
            "raw_slots": self.raw_slots if self.raw_slots is not None else self.slots,
            "confidences": {k: round(float(v), 6) for k, v in self.confidences.items()},
            "abstained": self.abstained,
            "has_stainless_ambig": self.has_stainless_ambig,
            "has_conflict": self.has_conflict,
            "has_unit_conflict": self.has_unit_conflict,
            "has_ambiguous_box": self.has_ambiguous_box,
            "has_negation": self.has_negation,
            "latency_ms": round(float(self.latency_ms), 4),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PredictionRecord:
        slots = empty_canonical_slots()
        slots.update(raw.get("slots") or {})
        raw_slots = None
        if raw.get("raw_slots") is not None:
            raw_slots = empty_canonical_slots()
            raw_slots.update(raw["raw_slots"])
        return cls(
            id=str(raw.get("id", "")),
            text=str(raw["text"]),
            spans=[EntitySpan.from_dict(s) for s in raw.get("spans") or []],
            slots=slots,
            raw_slots=raw_slots,
            confidences={k: float(v) for k, v in (raw.get("confidences") or {}).items()},
            abstained=list(raw.get("abstained") or []),
            has_stainless_ambig=bool(raw.get("has_stainless_ambig", False)),
            has_conflict=bool(raw.get("has_conflict", False)),
            has_unit_conflict=bool(raw.get("has_unit_conflict", False)),
            has_ambiguous_box=bool(raw.get("has_ambiguous_box", False)),
            has_negation=bool(raw.get("has_negation", False)),
            latency_ms=float(raw.get("latency_ms", 0.0)),
        )


class ExtractionPredictor(Protocol):
    name: str

    def predict_one(self, text: str) -> PredictionRecord: ...
