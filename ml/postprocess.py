"""Deterministic span-to-slot post-processing and French numeric parser.

Pure Python stdlib so both `ml/` evaluation and `backend/` ONNX serving share
the exact same parsing, conflict detection, and abstention rules. Numbers are
parsed strictly from verbatim AI-extracted spans — never invented.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from ml.schema import EntitySpan, empty_canonical_slots

_UNITS: dict[str, int] = {
    "zero": 0,
    "un": 1,
    "une": 1,
    "deux": 2,
    "trois": 3,
    "quatre": 4,
    "cinq": 5,
    "six": 6,
    "sept": 7,
    "huit": 8,
    "neuf": 9,
    "dix": 10,
    "onze": 11,
    "douze": 12,
    "treize": 13,
    "quatorze": 14,
    "quinze": 15,
    "seize": 16,
    "dix-sept": 17,
    "dix-huit": 18,
    "dix-neuf": 19,
}

_TENS: dict[str, int] = {
    "vingt": 20,
    "vingts": 20,
    "trente": 30,
    "quarante": 40,
    "cinquante": 50,
    "soixante": 60,
    "septante": 70,
    "huitante": 80,
    "octante": 80,
    "nonante": 90,
}

_THOUSANDS_RE = re.compile(r"(?<!\d)-?\d{1,3}(?:[\s\u00a0.]\d{3})+(?!\d)")
_PLAIN_INT_RE = re.compile(r"(?<!\d)-?\d+(?!\d)")


def _strip_accents_lower(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def _parse_french_words(text: str) -> int | None:
    cleaned = _strip_accents_lower(text).replace("-", " ")
    tokens = [t for t in re.findall(r"[a-z]+", cleaned) if t not in ("et",)]
    if not tokens:
        return None

    total = 0
    current = 0
    matched = False
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "quatre" and i + 1 < len(tokens) and tokens[i + 1] in ("vingt", "vingts"):
            current += 80
            matched = True
            i += 2
            continue
        if tok in _UNITS:
            current += _UNITS[tok]
            matched = True
        elif tok in _TENS:
            current += _TENS[tok]
            matched = True
        elif tok in ("cent", "cents"):
            current = (current if current else 1) * 100
            matched = True
        elif tok in ("mille", "milles"):
            total += (current if current else 1) * 1000
            current = 0
            matched = True
        else:
            # Stop on trailing non-number word if we already parsed a number.
            if matched:
                break
            return None
        i += 1

    return total + current if matched else None


def parse_french_int(span_text: str) -> int | None:
    """Parse an integer strictly from a single extracted span.

    Supports compact digits (`250`, `M6`, `Ø8`, `20mm`, `longueur 25`),
    thousands-grouped numbers (`1 000`, `1.000`, `1\\u00a0000`), negative/zero
    values (so callers can reject invalid quantities), and French number words
    (`deux cent cinquante`, `mille cinq cents`, `quatre-vingts`).
    """
    if not span_text or not span_text.strip():
        return None
    m_th = _THOUSANDS_RE.search(span_text)
    if m_th:
        digits = re.sub(r"[\s\u00a0.]", "", m_th.group(0))
        return int(digits)
    m_int = _PLAIN_INT_RE.search(span_text)
    if m_int:
        return int(m_int.group(0))
    return _parse_french_words(span_text)


def normalize_client_ref_span(span_text: str) -> str | None:
    cleaned = _strip_accents_lower(span_text).upper()
    alnum = "".join(ch for ch in cleaned if ch.isalnum())
    return alnum or None


# Map entity label -> slot name used for confidence threshold lookup.
LABEL_TO_SLOT: dict[str, str] = {
    "CLIENT_REF": "client_ref",
    "HEAD": "head",
    "THREAD": "thread_mm",
    "LENGTH": "length_mm",
    "GRADE": "grade",
    "QTY": "requested",
    "BOX_QTY": "boxes_requested",
    "UNITS_PER_BOX": "units_per_box",
    "UNIT": "unit",
}


@dataclass
class AssembledPrediction:
    slots: dict[str, Any] = field(default_factory=empty_canonical_slots)
    slot_spans: dict[str, EntitySpan] = field(default_factory=dict)
    confidences: dict[str, float] = field(default_factory=dict)
    abstained: list[dict[str, Any]] = field(default_factory=list)
    invalid_quantities: list[dict[str, Any]] = field(default_factory=list)
    has_stainless_ambig: bool = False
    has_conflict: bool = False
    conflict_fields: list[str] = field(default_factory=list)
    has_unit_conflict: bool = False
    has_ambiguous_box: bool = False
    has_negation: bool = False


def assemble_slots_from_spans(
    spans: list[EntitySpan],
    *,
    thresholds: dict[str, float] | None = None,
) -> AssembledPrediction:
    """Convert predicted `EntitySpan`s into canonical slots with safety checks."""
    out = AssembledPrediction()
    thr_map = thresholds or {}

    accepted_by_label: dict[str, list[tuple[EntitySpan, Any, float | None]]] = {}

    for sp in spans:
        if sp.label == "MATERIAL_AMBIG":
            out.has_stainless_ambig = True
            continue
        if sp.label == "NEGATED_ATTR":
            out.has_negation = True
            continue

        slot_name = LABEL_TO_SLOT.get(sp.label)
        if slot_name is None:
            continue

        value: Any = None
        if sp.label == "CLIENT_REF":
            value = normalize_client_ref_span(sp.text)
            # Reject bare metric dimension like M6-20 mistakenly tagged as CLIENT_REF.
            if re.fullmatch(r"m\s*\d+\s*-\s*\d+", sp.text.strip(), flags=re.IGNORECASE):
                out.abstained.append(
                    {
                        "field": slot_name,
                        "proposed_value": value,
                        "quote": sp.text,
                        "confidence": sp.confidence,
                        "rejection_reason": "client_ref_looks_like_metric_dimension",
                    }
                )
                continue
        elif sp.label in ("HEAD", "GRADE", "UNIT"):
            value = sp.canonical
            if value == "NONE":
                value = None
        elif sp.label in ("THREAD", "LENGTH", "QTY", "BOX_QTY", "UNITS_PER_BOX"):
            value = parse_french_int(sp.text)
            if sp.label in ("QTY", "BOX_QTY", "UNITS_PER_BOX") and value is not None and value <= 0:
                out.invalid_quantities.append(
                    {
                        "field": slot_name,
                        "raw_value": value,
                        "source_text": sp.text,
                        "start": sp.start,
                        "end": sp.end,
                        "reason": "non_positive_quantity",
                    }
                )
                continue
            if sp.label in ("THREAD", "LENGTH") and value is not None and value <= 0:
                continue

        if value is None:
            continue

        conf = sp.confidence
        # Record raw confidence for calibration/risk-coverage inspection even if abstained.
        prev_c = out.confidences.get(slot_name)
        if conf is not None and (prev_c is None or conf > prev_c):
            out.confidences[slot_name] = float(conf)

        min_conf = thr_map.get(slot_name)
        if min_conf is not None and conf is not None and conf < min_conf:
            out.abstained.append(
                {
                    "field": slot_name,
                    "proposed_value": value,
                    "quote": sp.text,
                    "start": sp.start,
                    "end": sp.end,
                    "confidence": round(float(conf), 6),
                    "threshold": round(float(min_conf), 6),
                    "rejection_reason": "low_calibrated_confidence",
                }
            )
            continue

        accepted_by_label.setdefault(sp.label, []).append((sp, value, conf))

    def _pick_unique(label: str, slot_name: str) -> None:
        items = accepted_by_label.get(label)
        if not items:
            return
        distinct = {val for _, val, _ in items}
        if len(distinct) > 1:
            out.has_conflict = True
            out.conflict_fields.append(slot_name)
            out.slots[slot_name] = None
            return
        sp0, val0, conf0 = items[0]
        out.slots[slot_name] = val0
        out.slot_spans[slot_name] = sp0
        if conf0 is not None:
            out.confidences[slot_name] = float(conf0)

    for lbl, sl in (
        ("CLIENT_REF", "client_ref"),
        ("HEAD", "head"),
        ("THREAD", "thread_mm"),
        ("LENGTH", "length_mm"),
        ("GRADE", "grade"),
    ):
        _pick_unique(lbl, sl)

    # Units (prefer BOX when both box_qty and piece qty appear in a unit-conflict line).
    unit_items = accepted_by_label.get("UNIT", [])
    if unit_items:
        box_unit = next((it for it in unit_items if it[1] == "BOX"), None)
        chosen_u = box_unit if box_unit and accepted_by_label.get("BOX_QTY") else unit_items[0]
        out.slots["unit"] = chosen_u[1]
        out.slot_spans["unit"] = chosen_u[0]

    box_items = accepted_by_label.get("BOX_QTY", [])
    pack_items = accepted_by_label.get("UNITS_PER_BOX", [])
    qty_items = accepted_by_label.get("QTY", [])

    boxes_val: int | None = None
    pack_val: int | None = None
    if box_items:
        distinct_b = {v for _, v, _ in box_items}
        if len(distinct_b) == 1:
            boxes_val = box_items[0][1]
            out.slots["boxes_requested"] = boxes_val
            out.slot_spans["boxes_requested"] = box_items[0][0]
        else:
            out.has_conflict = True
            out.conflict_fields.append("boxes_requested")

    if pack_items:
        distinct_p = {v for _, v, _ in pack_items}
        if len(distinct_p) == 1:
            pack_val = pack_items[0][1]
            out.slots["units_per_box"] = pack_val
            out.slot_spans["units_per_box"] = pack_items[0][0]
        else:
            out.has_conflict = True
            out.conflict_fields.append("units_per_box")

    qty_val: int | None = None
    if qty_items:
        distinct_q = {v for _, v, _ in qty_items}
        if len(distinct_q) == 1:
            qty_val = qty_items[0][1]
            out.slot_spans["requested"] = qty_items[0][0]
        else:
            out.has_unit_conflict = True

    if boxes_val is not None and pack_val is not None:
        computed = boxes_val * pack_val
        if qty_val is not None and qty_val != computed:
            out.has_unit_conflict = True
            out.slots["requested"] = None
            out.slots["unit"] = "BOX"
        else:
            out.slots["requested"] = computed
            if "requested" not in out.confidences:
                bc = out.confidences.get("boxes_requested")
                pc = out.confidences.get("units_per_box")
                if bc is not None and pc is not None:
                    out.confidences["requested"] = min(bc, pc)
            if "requested" not in out.slot_spans:
                out.slot_spans["requested"] = box_items[0][0]
    elif boxes_val is not None and pack_val is None:
        if qty_val is not None:
            out.slots["requested"] = qty_val
        else:
            out.has_ambiguous_box = True
    elif qty_val is not None and not out.has_unit_conflict:
        out.slots["requested"] = qty_val

    return out
