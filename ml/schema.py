"""Shared 3-tier label taxonomy, generic Unicode pre-tokenizer, and JSONL schemas.

Kept strictly Python standard-library only so both `ml/` training pipelines and
lightweight `backend/` ONNX serving / CI tests can import it without requiring
`torch`, `transformers`, or `numpy`.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

SCHEMA_VERSION = "2.0.0"

LineIntent = Literal["ITEM_LINE", "CONTEXT_META", "NON_ITEM_NOISE"]
LINE_INTENTS: tuple[LineIntent, ...] = ("ITEM_LINE", "CONTEXT_META", "NON_ITEM_NOISE")

# 11 span-level entity types -> 45 BIOES tags including "O".
ENTITY_TYPES: tuple[str, ...] = (
    "CLIENT_REF",
    "HEAD",
    "THREAD",
    "LENGTH",
    "GRADE",
    "MATERIAL_AMBIG",
    "QTY",
    "BOX_QTY",
    "UNITS_PER_BOX",
    "UNIT",
    "NEGATED_ATTR",
)
ENTITY_TYPE_SET: frozenset[str] = frozenset(ENTITY_TYPES)

BIOES_LABELS: tuple[str, ...] = ("O",) + tuple(
    f"{prefix}-{entity}" for entity in ENTITY_TYPES for prefix in ("B", "I", "E", "S")
)
LABEL2ID: dict[str, int] = {label: idx for idx, label in enumerate(BIOES_LABELS)}
ID2LABEL: dict[int, str] = {idx: label for idx, label in enumerate(BIOES_LABELS)}

# Tier-3 canonical multi-task classification heads.
HEAD_CLASSES: tuple[str, ...] = ("NONE", "CHC", "TH", "FHC")
GRADE_CLASSES: tuple[str, ...] = ("NONE", "A2", "A4")
UNIT_CLASSES: tuple[str, ...] = ("NONE", "PIECE", "BOX")

HEAD2ID: dict[str, int] = {c: i for i, c in enumerate(HEAD_CLASSES)}
GRADE2ID: dict[str, int] = {c: i for i, c in enumerate(GRADE_CLASSES)}
UNIT2ID: dict[str, int] = {c: i for i, c in enumerate(UNIT_CLASSES)}

# 9 canonical RFQ line slots graded by extraction evaluation.
CANONICAL_SLOTS: tuple[str, ...] = (
    "client_ref",
    "head",
    "thread_mm",
    "length_mm",
    "grade",
    "requested",
    "boxes_requested",
    "units_per_box",
    "unit",
)
CANONICAL_SLOT_SET: frozenset[str] = frozenset(CANONICAL_SLOTS)

# 9 difficulty / noise slices tracked across reports.
NOISE_SLICES: tuple[str, ...] = (
    "clean",
    "typos_ocr",
    "synonyms_norms",
    "reordered_prose",
    "distractor_numbers",
    "negation_and_conflict",
    "ambiguous_missing",
    "unseen_oov_refs_dims",
    "multi_line_email",
)
NOISE_SLICE_SET: frozenset[str] = frozenset(NOISE_SLICES)


class SpanAlignmentError(ValueError):
    """Raised when a character span cannot be aligned cleanly to token offsets."""


@dataclass(frozen=True, slots=True)
class TokenSpan:
    """Single pre-tokenized unit with exact half-open `[start, end)` char offsets."""

    text: str
    start: int
    end: int
    kind: Literal["L", "D", "P"]  # Unicode letter run, decimal digit run, single punct/symbol


def _char_kind(ch: str) -> Literal["W", "L", "M", "D", "P"]:
    if ch.isspace():
        return "W"
    cat = unicodedata.category(ch)
    if cat == "Nd":
        return "D"
    major = cat[0]
    if major == "L":
        return "L"
    if major == "M":
        return "M"
    if major == "Z":
        return "W"
    return "P"


def unicode_pretokenize(text: str) -> list[TokenSpan]:
    """Split text on generic Unicode letter/digit/punctuation transitions.

    Contains zero domain-specific rules or regexes. Compound industrial strings
    such as ``M6x20``, ``250pcs``, ``V-17``, ``316L``, and ``l'inox`` are split
    deterministically at script/category boundaries while preserving exact
    character offsets (``text[t.start:t.end] == t.text``). Combining marks (e.g.
    NFD accents) stay attached to the preceding letter token.
    """
    tokens: list[TokenSpan] = []
    n = len(text)
    i = 0
    while i < n:
        kind = _char_kind(text[i])
        if kind == "W":
            i += 1
            continue
        if kind == "P":
            tokens.append(TokenSpan(text=text[i], start=i, end=i + 1, kind="P"))
            i += 1
            continue
        if kind == "D":
            j = i + 1
            while j < n and _char_kind(text[j]) == "D":
                j += 1
            tokens.append(TokenSpan(text=text[i:j], start=i, end=j, kind="D"))
            i = j
            continue
        # Letter run (also absorbing combining marks so NFD accents stay intact).
        j = i + 1
        while j < n and _char_kind(text[j]) in ("L", "M"):
            j += 1
        tokens.append(TokenSpan(text=text[i:j], start=i, end=j, kind="L"))
        i = j
    return tokens


@dataclass(frozen=True)
class EntitySpan:
    """Annotated entity span over the original untokenized line text."""

    label: str
    start: int
    end: int
    text: str
    canonical: str | int | None = None
    confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "label": self.label,
            "start": self.start,
            "end": self.end,
            "text": self.text,
        }
        if self.canonical is not None:
            data["canonical"] = self.canonical
        if self.confidence is not None:
            data["confidence"] = round(float(self.confidence), 6)
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> EntitySpan:
        return cls(
            label=str(raw["label"]),
            start=int(raw["start"]),
            end=int(raw["end"]),
            text=str(raw["text"]),
            canonical=raw.get("canonical"),
            confidence=float(raw["confidence"]) if raw.get("confidence") is not None else None,
        )


def _split_tag(tag: str) -> tuple[str, str]:
    if tag == "O":
        return "O", ""
    prefix, entity = tag.split("-", 1)
    return prefix, entity


def build_bioes_transition_constraints() -> tuple[list[bool], list[bool], list[list[bool]]]:
    """Return `(allowed_start, allowed_end, allowed_trans)` boolean masks for BIOES."""
    num_tags = len(BIOES_LABELS)
    allowed_start = [False] * num_tags
    allowed_end = [False] * num_tags
    allowed_trans = [[False] * num_tags for _ in range(num_tags)]

    for i, tag_i in enumerate(BIOES_LABELS):
        pi, ei = _split_tag(tag_i)
        if pi in ("O", "B", "S"):
            allowed_start[i] = True
        if pi in ("O", "E", "S"):
            allowed_end[i] = True
        for j, tag_j in enumerate(BIOES_LABELS):
            pj, ej = _split_tag(tag_j)
            same_entity_cont = pi in ("B", "I") and pj in ("I", "E") and ei == ej
            new_span_or_o = pi in ("O", "E", "S") and pj in ("O", "B", "S")
            if new_span_or_o or same_entity_cont:
                allowed_trans[i][j] = True

    return allowed_start, allowed_end, allowed_trans


def spans_to_bioes(tokens: list[TokenSpan], spans: list[EntitySpan]) -> list[str]:
    """Convert non-overlapping exact character spans into a BIOES tag sequence."""
    tags = ["O"] * len(tokens)
    if not spans:
        return tags

    start_to_idx = {tok.start: idx for idx, tok in enumerate(tokens)}
    end_to_idx = {tok.end: idx for idx, tok in enumerate(tokens)}

    sorted_spans = sorted(spans, key=lambda s: (s.start, s.end))
    prev_end = -1
    for span in sorted_spans:
        if span.label not in ENTITY_TYPE_SET:
            raise SpanAlignmentError(f"Unknown entity label {span.label!r}")
        if span.start < 0 or span.end <= span.start:
            raise SpanAlignmentError(f"Invalid span bounds [{span.start}, {span.end})")
        if span.start < prev_end:
            raise SpanAlignmentError(
                f"Overlapping span {span!r} starts before previous span end {prev_end}"
            )
        if span.start not in start_to_idx or span.end not in end_to_idx:
            raise SpanAlignmentError(
                f"Span {span.label}[{span.start}:{span.end}]={span.text!r} does not align "
                f"with pre-tokenizer boundaries"
            )
        first = start_to_idx[span.start]
        last = end_to_idx[span.end]
        if first > last:
            raise SpanAlignmentError(f"Inverted token span for {span!r}")
        if first == last:
            tags[first] = f"S-{span.label}"
        else:
            tags[first] = f"B-{span.label}"
            for k in range(first + 1, last):
                tags[k] = f"I-{span.label}"
            tags[last] = f"E-{span.label}"
        prev_end = span.end

    return tags


def bioes_to_spans(tokens: list[TokenSpan], tags: list[str], text: str) -> list[EntitySpan]:
    """Decode a BIOES tag sequence back into exact-offset `EntitySpan` objects.

    Gracefully repairs illegal transitions produced by unconstrained decoders.
    """
    if len(tokens) != len(tags):
        raise ValueError(f"Length mismatch: {len(tokens)} tokens vs {len(tags)} tags")

    spans: list[EntitySpan] = []
    cur_label: str | None = None
    cur_start_idx: int | None = None

    def _flush(end_idx: int) -> None:
        nonlocal cur_label, cur_start_idx
        if cur_label is not None and cur_start_idx is not None:
            c_start = tokens[cur_start_idx].start
            c_end = tokens[end_idx].end
            spans.append(
                EntitySpan(
                    label=cur_label,
                    start=c_start,
                    end=c_end,
                    text=text[c_start:c_end],
                )
            )
        cur_label = None
        cur_start_idx = None

    for idx, tag in enumerate(tags):
        prefix, entity = _split_tag(tag)
        if prefix == "O":
            _flush(idx - 1)
        elif prefix == "S":
            _flush(idx - 1)
            tok = tokens[idx]
            spans.append(
                EntitySpan(
                    label=entity, start=tok.start, end=tok.end, text=text[tok.start : tok.end]
                )
            )
        elif prefix == "B":
            _flush(idx - 1)
            cur_label = entity
            cur_start_idx = idx
        elif prefix == "I":
            if cur_label != entity:
                _flush(idx - 1)
                cur_label = entity
                cur_start_idx = idx
        elif prefix == "E":
            if cur_label == entity and cur_start_idx is not None:
                _flush(idx)
            else:
                _flush(idx - 1)
                tok = tokens[idx]
                spans.append(
                    EntitySpan(
                        label=entity, start=tok.start, end=tok.end, text=text[tok.start : tok.end]
                    )
                )
        else:
            raise ValueError(f"Invalid BIOES tag: {tag!r}")

    _flush(len(tokens) - 1)
    return spans


def empty_canonical_slots() -> dict[str, Any]:
    return {slot: None for slot in CANONICAL_SLOTS}


@dataclass
class RfqExample:
    """Single RFQ line annotated with exact spans, canonical slots, and slices."""

    id: str
    split: str
    text: str
    spans: list[EntitySpan] = field(default_factory=list)
    slots: dict[str, Any] = field(default_factory=empty_canonical_slots)
    slices: list[str] = field(default_factory=list)
    template_family_id: str = "manual"
    intent: LineIntent = "ITEM_LINE"
    has_stainless_ambig: bool = False
    has_conflict: bool = False
    has_unit_conflict: bool = False
    has_ambiguous_box: bool = False
    has_negation: bool = False
    has_multiple_items: bool = False
    customer_id: str | None = None
    expected_route: str | None = None
    expected_sku: str | None = None
    ranking_target_sku: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> list[TokenSpan]:
        if not self.id.strip():
            raise ValueError("Example id must be non-empty")
        if self.intent not in LINE_INTENTS:
            raise ValueError(f"Invalid intent {self.intent!r} in {self.id}")
        unknown_slots = set(self.slots) - CANONICAL_SLOT_SET
        if unknown_slots:
            raise ValueError(f"Unknown canonical slots {sorted(unknown_slots)} in {self.id}")
        unknown_slices = set(self.slices) - NOISE_SLICE_SET
        if unknown_slices:
            raise ValueError(f"Unknown slices {sorted(unknown_slices)} in {self.id}")
        if self.slots.get("head") not in (None, "CHC", "TH", "FHC"):
            raise ValueError(f"Invalid canonical head {self.slots.get('head')!r} in {self.id}")
        if self.slots.get("grade") not in (None, "A2", "A4"):
            raise ValueError(f"Invalid canonical grade {self.slots.get('grade')!r} in {self.id}")
        if self.slots.get("unit") not in (None, "PIECE", "BOX"):
            raise ValueError(f"Invalid canonical unit {self.slots.get('unit')!r} in {self.id}")
        for span in self.spans:
            actual = self.text[span.start : span.end]
            if actual != span.text:
                raise SpanAlignmentError(
                    f"{self.id}: span {span.label}[{span.start}:{span.end}] "
                    f"expected {span.text!r}, got {actual!r}"
                )
        tokens = unicode_pretokenize(self.text)
        tags = spans_to_bioes(tokens, self.spans)
        decoded = bioes_to_spans(tokens, tags, self.text)
        sorted_spans = sorted(self.spans, key=lambda x: (x.start, x.end))
        orig_tuples = [(s.label, s.start, s.end, s.text) for s in sorted_spans]
        dec_tuples = [(s.label, s.start, s.end, s.text) for s in decoded]
        if orig_tuples != dec_tuples:
            raise SpanAlignmentError(
                f"{self.id}: BIOES round-trip mismatch {orig_tuples!r} != {dec_tuples!r}"
            )
        return tokens

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "id": self.id,
            "split": self.split,
            "text": self.text,
            "intent": self.intent,
            "spans": [s.to_dict() for s in self.spans],
            "slots": {slot: self.slots.get(slot) for slot in CANONICAL_SLOTS},
            "slices": list(self.slices),
            "template_family_id": self.template_family_id,
            "has_stainless_ambig": self.has_stainless_ambig,
            "has_conflict": self.has_conflict,
            "has_unit_conflict": self.has_unit_conflict,
            "has_ambiguous_box": self.has_ambiguous_box,
            "has_negation": self.has_negation,
            "has_multiple_items": self.has_multiple_items,
            "customer_id": self.customer_id,
            "expected_route": self.expected_route,
            "expected_sku": self.expected_sku,
            "ranking_target_sku": self.ranking_target_sku,
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> RfqExample:
        slots = empty_canonical_slots()
        for k, v in (raw.get("slots") or {}).items():
            slots[k] = v
        return cls(
            id=str(raw["id"]),
            split=str(raw["split"]),
            text=str(raw["text"]),
            spans=[EntitySpan.from_dict(s) for s in raw.get("spans") or []],
            slots=slots,
            slices=list(raw.get("slices") or []),
            template_family_id=str(raw.get("template_family_id", "manual")),
            intent=raw.get("intent", "ITEM_LINE"),
            has_stainless_ambig=bool(raw.get("has_stainless_ambig", False)),
            has_conflict=bool(raw.get("has_conflict", False)),
            has_unit_conflict=bool(raw.get("has_unit_conflict", False)),
            has_ambiguous_box=bool(raw.get("has_ambiguous_box", False)),
            has_negation=bool(raw.get("has_negation", False)),
            has_multiple_items=bool(raw.get("has_multiple_items", False)),
            customer_id=raw.get("customer_id"),
            expected_route=raw.get("expected_route"),
            expected_sku=raw.get("expected_sku"),
            ranking_target_sku=raw.get("ranking_target_sku"),
            meta=dict(raw.get("meta") or {}),
        )


@dataclass(frozen=True)
class EmailLineRecord:
    line_no: int
    text: str
    intent: LineIntent
    rfq_example_id: str | None = None


@dataclass
class EmailExample:
    """Multi-line raw French email with per-line intent annotations."""

    id: str
    split: str
    template_family_id: str
    lines: list[EmailLineRecord]
    customer_id: str | None = None

    @property
    def raw_text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "id": self.id,
            "split": self.split,
            "template_family_id": self.template_family_id,
            "customer_id": self.customer_id,
            "lines": [asdict(line) for line in self.lines],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> EmailExample:
        return cls(
            id=str(raw["id"]),
            split=str(raw["split"]),
            template_family_id=str(raw.get("template_family_id", "manual")),
            customer_id=raw.get("customer_id"),
            lines=[
                EmailLineRecord(
                    line_no=int(ln["line_no"]),
                    text=str(ln["text"]),
                    intent=ln["intent"],
                    rfq_example_id=ln.get("rfq_example_id"),
                )
                for ln in raw["lines"]
            ],
        )


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for rec in records:
            handle.write(json.dumps(rec, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if line:
                rows.append(json.loads(line))
    return rows
