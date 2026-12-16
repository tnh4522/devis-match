"""Convert legacy v1.0 RFQ splits (`dev`, `challenge`, `test`) to v2 JSONL spans.

Uses the frozen v1.0 deterministic parser (`backend/app/extraction/rules.py`) to
bootstrap clean spans, plus explicit verified overrides for hard challenge lines
(`CH-001`..`CH-003`, `CH-009`..`CH-012`) so v2.0 models can be compared directly
against v1.0 baselines and the archived Gemini challenge run.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.extraction.rules import extract_line_attributes  # noqa: E402
from ml.data.parse_inline_gold import parse_inline_line  # noqa: E402
from ml.schema import EntitySpan, RfqExample, empty_canonical_slots, write_jsonl  # noqa: E402

# Explicit hand-verified inline markup for lines containing typos/synonyms/conflicts
# where v1.0 regex intentionally could not extract the head span.
CHALLENGE_OVERRIDES: dict[str, tuple[str, list[str], dict[str, Any]]] = {
    "CH-001": (
        "[200|QTY:200] [pcs|UNIT:PIECE], vis à [tête cylindriqe à six pans creux|HEAD:CHC], "
        "[M6|THREAD:6]x[20|LENGTH:20], inox [A2|GRADE:A2].",
        ["typos_ocr"],
        {"expected_route_v2": "DRAFT", "expected_sku_v2": "CHC-06-020-A2"},
    ),
    "CH-002": (
        "[100|QTY:100] [vis|UNIT:PIECE] [BTR|HEAD:CHC] "
        "[M6|THREAD:6]x[20|LENGTH:20] inox [A4|GRADE:A4].",
        ["synonyms_norms"],
        {"expected_route_v2": "DRAFT", "expected_sku_v2": "CHC-06-020-A4"},
    ),
    "CH-003": (
        "[200|QTY:200] [pcs|UNIT:PIECE], vis à [tête six pans creux cylindrique|HEAD:CHC], "
        "[M6|THREAD:6]x[20|LENGTH:20], inox [A2|GRADE:A2].",
        ["reordered_prose", "synonyms_norms"],
        {"expected_route_v2": "DRAFT", "expected_sku_v2": "CHC-06-020-A2"},
    ),
    "CH-009": (
        "[4|BOX_QTY:4] [boîtes|UNIT:BOX] de [50|UNITS_PER_BOX:50], soit "
        "[250|QTY:250] [pièces|UNIT:PIECE] vis [CHC|HEAD:CHC] "
        "[M4|THREAD:4]x[12|LENGTH:12] [A4|GRADE:A4].",
        ["negation_and_conflict"],
        {"has_unit_conflict": True},
    ),
}

_UNIT_MAP = {
    "piece": "PIECE",
    "pieces": "PIECE",
    "pièce": "PIECE",
    "pièces": "PIECE",
    "pcs": "PIECE",
    "pc": "PIECE",
    "pces": "PIECE",
    "pce": "PIECE",
    "unit": "PIECE",
    "units": "PIECE",
    "unite": "PIECE",
    "unites": "PIECE",
    "unité": "PIECE",
    "unités": "PIECE",
    "vis": "PIECE",
    "box": "BOX",
    "boxes": "BOX",
    "boite": "BOX",
    "boites": "BOX",
    "boîte": "BOX",
    "boîtes": "BOX",
}


def _find_inox_span(text: str, existing: list[EntitySpan]) -> EntitySpan | None:
    low = text.lower()
    idx = low.find("inox")
    if idx == -1:
        return None
    end = idx + 4
    while end < len(text) and text[end].isalpha():
        end += 1
    for sp in existing:
        if not (end <= sp.start or idx >= sp.end):
            return None
    return EntitySpan("MATERIAL_AMBIG", idx, end, text[idx:end], None)


def _convert_via_rules(
    rfq_id: str, split: str, row: dict[str, str], exp: dict[str, str]
) -> RfqExample:
    text = row["request_fr"]
    if rfq_id in CHALLENGE_OVERRIDES:
        markup, slices, extra = CHALLENGE_OVERRIDES[rfq_id]
        plain, spans = parse_inline_line(markup)
        if plain != text:
            raise AssertionError(f"{rfq_id}: override text mismatch {plain!r} != {text!r}")
        slots = empty_canonical_slots()
        for sp in spans:
            if sp.label == "HEAD":
                slots["head"] = sp.canonical
            elif sp.label == "GRADE":
                slots["grade"] = sp.canonical
            elif sp.label == "THREAD":
                slots["thread_mm"] = sp.canonical
            elif sp.label == "LENGTH":
                slots["length_mm"] = sp.canonical
            elif sp.label == "QTY":
                slots["requested"] = sp.canonical
            elif sp.label == "BOX_QTY":
                slots["boxes_requested"] = sp.canonical
            elif sp.label == "UNITS_PER_BOX":
                slots["units_per_box"] = sp.canonical
            elif sp.label == "UNIT" and slots["unit"] is None:
                slots["unit"] = sp.canonical
        if extra.get("has_unit_conflict"):
            slots["requested"] = None
        ex = RfqExample(
            id=rfq_id,
            split=f"legacy_v1_{split}",
            text=text,
            spans=spans,
            slots=slots,
            slices=slices,
            template_family_id=f"legacy_{rfq_id}",
            has_unit_conflict=bool(extra.get("has_unit_conflict", False)),
            customer_id=row.get("customer_id") or None,
            expected_route=extra.get("expected_route_v2") or exp.get("route") or None,
            expected_sku=extra.get("expected_sku_v2") or exp.get("sku") or None,
            ranking_target_sku=row.get("ranking_target_sku") or None,
            meta={
                "legacy_v1_route": exp.get("route") or None,
                "legacy_v1_sku": exp.get("sku") or None,
            },
        )
        ex.validate()
        return ex

    ext = extract_line_attributes(text)
    spans: list[EntitySpan] = []
    slots = empty_canonical_slots()

    def _add_bounds(start: int, end: int, label: str, canonical: Any) -> None:
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if start >= end:
            return
        for sp in spans:
            if not (end <= sp.start or start >= sp.end):
                return
        spans.append(EntitySpan(label, start, end, text[start:end], canonical))

    def _add(field_obj: Any, label: str, canonical: Any) -> None:
        if field_obj is None:
            return
        _add_bounds(int(field_obj.start), int(field_obj.end), label, canonical)

    if ext.client_ref:
        norm_ref = "".join(ch for ch in ext.client_ref.value.upper() if ch.isalnum())
        slots["client_ref"] = norm_ref
        _add(ext.client_ref, "CLIENT_REF", norm_ref)
    if ext.head:
        slots["head"] = ext.head.value
        _add(ext.head, "HEAD", ext.head.value)
    if ext.thread_mm:
        slots["thread_mm"] = int(ext.thread_mm.value)
        st, en = int(ext.thread_mm.start), int(ext.thread_mm.end)
        # If rules returned the full "M6 x 20" span, narrow THREAD to "M6".
        if ext.length_mm is not None and en > int(ext.length_mm.start):
            en = int(ext.length_mm.start)
        while en > st and text[en - 1] in "xX×-–— ":
            en -= 1
        _add_bounds(st, en, "THREAD", int(ext.thread_mm.value))
    if ext.length_mm:
        slots["length_mm"] = int(ext.length_mm.value)
        st, en = int(ext.length_mm.start), int(ext.length_mm.end)
        while st < en and text[st] in "xX×-–— ":
            st += 1
        _add_bounds(st, en, "LENGTH", int(ext.length_mm.value))
    if ext.grade:
        slots["grade"] = ext.grade.value
        st, en = int(ext.grade.start), int(ext.grade.end)
        m_g = re.search(rf"\b{re.escape(ext.grade.value)}\b", text[st:en], flags=re.IGNORECASE)
        if m_g:
            _add_bounds(st + m_g.start(), st + m_g.end(), "GRADE", ext.grade.value)
        else:
            _add_bounds(st, en, "GRADE", ext.grade.value)
    if ext.boxes_requested:
        slots["boxes_requested"] = int(ext.boxes_requested.value)
        st, en = int(ext.boxes_requested.start), int(ext.boxes_requested.end)
        # Narrow BOX_QTY to leading integer token if rules included "4 boîtes de 50".
        m_box = re.search(r"\d+", text[st:en])
        if m_box:
            _add_bounds(
                st + m_box.start(), st + m_box.end(), "BOX_QTY", int(ext.boxes_requested.value)
            )
        else:
            _add_bounds(st, en, "BOX_QTY", int(ext.boxes_requested.value))
    if ext.units_per_box:
        slots["units_per_box"] = int(ext.units_per_box.value)
        st, en = int(ext.units_per_box.start), int(ext.units_per_box.end)
        m_pk = re.search(rf"\b{int(ext.units_per_box.value)}\b", text[st:en])
        if m_pk:
            _add_bounds(
                st + m_pk.start(), st + m_pk.end(), "UNITS_PER_BOX", int(ext.units_per_box.value)
            )
        else:
            _add_bounds(st, en, "UNITS_PER_BOX", int(ext.units_per_box.value))
    if ext.requested:
        slots["requested"] = int(ext.requested.value)
        if ext.requested.method != "computed_from_boxes":
            st, en = int(ext.requested.start), int(ext.requested.end)
            m_num = re.search(r"\d+(?:[\s\u00a0.]\d{3})*", text[st:en])
            if m_num:
                _add_bounds(st + m_num.start(), st + m_num.end(), "QTY", int(ext.requested.value))
            else:
                _add_bounds(st, en, "QTY", int(ext.requested.value))
    if ext.unit:
        st, en = int(ext.unit.start), int(ext.unit.end)
        m_u = re.search(r"[A-Za-zÀ-ÿ]+", text[st:en])
        u_surface = m_u.group(0) if m_u else text[st:en].strip()
        norm_u = _UNIT_MAP.get(ext.unit.value.lower().strip()) or _UNIT_MAP.get(u_surface.lower())
        if norm_u is None:
            low_u = f"{ext.unit.value} {u_surface}".lower()
            norm_u = "BOX" if "boit" in low_u or "boît" in low_u or "box" in low_u else "PIECE"
        slots["unit"] = norm_u
        if m_u:
            _add_bounds(st + m_u.start(), st + m_u.end(), "UNIT", norm_u)
        else:
            _add_bounds(st, en, "UNIT", norm_u)

    # Ensure no overlaps before validation (sort by start).
    if ext.stainless_mentioned and ext.grade is None:
        amb = _find_inox_span(text, spans)
        if amb is not None:
            spans.append(amb)

    spans.sort(key=lambda s: (s.start, s.end))
    slices: list[str] = []
    if ext.stainless_mentioned and ext.grade is None:
        slices.append("ambiguous_missing")
    if row.get("group") == "alias_conflict" and "1 €" in text:
        slices.append("distractor_numbers")
    if not slices:
        slices.append("clean")

    # Sanity check against legacy expected requested count.
    exp_req = int(exp["requested"]) if exp.get("requested") else None
    if exp_req is not None and slots["requested"] != exp_req:
        raise AssertionError(f"{rfq_id}: requested mismatch {slots['requested']} != {exp_req}")

    ex = RfqExample(
        id=rfq_id,
        split=f"legacy_v1_{split}",
        text=text,
        spans=spans,
        slots=slots,
        slices=sorted(set(slices)),
        template_family_id=f"legacy_{rfq_id}",
        has_stainless_ambig=bool(ext.stainless_mentioned and ext.grade is None),
        has_unit_conflict=bool(ext.unit_conflict),
        has_ambiguous_box=bool(ext.ambiguous_box_unit),
        customer_id=row.get("customer_id") or None,
        expected_route=exp.get("route") or None,
        expected_sku=exp.get("sku") or None,
        ranking_target_sku=row.get("ranking_target_sku") or None,
        meta={"legacy_v1_route": exp.get("route") or None, "legacy_v1_sku": exp.get("sku") or None},
    )
    ex.validate()
    return ex


def build_legacy(output_dir: Path, *, include_test: bool = False) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        (
            "dev",
            REPO_ROOT / "data/rfq/rfq_dev.csv",
            REPO_ROOT / "evaluation/ground_truth/expected_dev.csv",
        ),
        (
            "challenge",
            REPO_ROOT / "evaluation/challenge/challenge_rfq.csv",
            REPO_ROOT / "evaluation/challenge/challenge_expected.csv",
        ),
    ]
    if include_test:
        specs.append(
            (
                "test",
                REPO_ROOT / "data/rfq/rfq_test.csv",
                REPO_ROOT / "evaluation/ground_truth/expected_test.csv",
            )
        )

    summary: dict[str, Any] = {}
    for split, rfq_path, exp_path in specs:
        with exp_path.open("r", encoding="utf-8", newline="") as handle:
            exp_map = {r["rfq_id"]: r for r in csv.DictReader(handle)}
        examples: list[RfqExample] = []
        with rfq_path.open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                rfq_id = row["rfq_id"]
                examples.append(_convert_via_rules(rfq_id, split, row, exp_map[rfq_id]))
        out_path = output_dir / f"legacy_v1_{split}.jsonl"
        write_jsonl(out_path, [ex.to_dict() for ex in examples])
        summary[split] = {
            "count": len(examples),
            "sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
        }
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build v2-schema JSONL from legacy v1.0 RFQ splits."
    )
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "ml/data/datasets/legacy_v1")
    parser.add_argument("--include-test", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            build_legacy(args.output_dir.resolve(), include_test=args.include_test), indent=2
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
