"""Parse human-written inline-markup RFQ files into validated exact-offset JSONL.

Markup format (one annotated record per block, separated by blank lines):

    # id: GOLD-001
    # slices: typos_ocr, synonyms_norms
    # customer: cust_atelier_nord
    # route: DRAFT
    # sku: CHC-06-020-A4
    [100|QTY] [vis|UNIT:PIECE] [BTR|HEAD:CHC] [M6|THREAD:6]x[20|LENGTH:20] en [316L|GRADE:A4].

And optional multi-line email markup (`--mode email`):

    === EMAIL GOLD-EM-001 ===
    META|Objet : Demande de prix urgente
    NOISE|Bonjour,
    ITEM|- 100 vis BTR M6x20 en 316L
    NOISE|Cordialement, Jean

Usage:
    python -m ml.data.parse_inline_gold --input gold_lines.txt --output gold.jsonl
    python -m ml.data.parse_inline_gold --mode email --input gold_em.txt --output em.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ml.schema import (
    ENTITY_TYPE_SET,
    LINE_INTENTS,
    EmailExample,
    EmailLineRecord,
    EntitySpan,
    RfqExample,
    empty_canonical_slots,
    write_jsonl,
)

_SPAN_RE = re.compile(r"\[([^\[\]|]+)\|([A-Z_]+)(?::([^\[\]|]*))?\]")


def _parse_canonical(label: str, raw: str | None) -> str | int | None:
    if raw is None or raw.strip() == "":
        return None
    val = raw.strip()
    if label in ("THREAD", "LENGTH", "QTY", "BOX_QTY", "UNITS_PER_BOX"):
        return int(val)
    if label in ("HEAD", "GRADE", "UNIT"):
        return val.upper()
    if label == "CLIENT_REF":
        return "".join(ch for ch in val.upper() if ch.isalnum())
    return val


def parse_inline_line(markup: str) -> tuple[str, list[EntitySpan]]:
    """Strip inline `[text|LABEL:CANONICAL]` tags and return `(plain_text, spans)`."""
    plain_parts: list[str] = []
    spans: list[EntitySpan] = []
    cursor = 0
    out_len = 0

    for match in _SPAN_RE.finditer(markup):
        if match.start() > cursor:
            seg = markup[cursor : match.start()]
            plain_parts.append(seg)
            out_len += len(seg)
        span_text, label, raw_canon = match.group(1), match.group(2), match.group(3)
        if label not in ENTITY_TYPE_SET:
            raise ValueError(f"Unknown inline label {label!r} in {markup!r}")
        start = out_len
        plain_parts.append(span_text)
        out_len += len(span_text)
        spans.append(
            EntitySpan(
                label=label,
                start=start,
                end=out_len,
                text=span_text,
                canonical=_parse_canonical(label, raw_canon),
            )
        )
        cursor = match.end()

    if cursor < len(markup):
        plain_parts.append(markup[cursor:])

    plain = "".join(plain_parts)
    if "[" in plain or "]" in plain:
        raise ValueError(f"Unclosed or stray bracket after parsing inline markup: {plain!r}")
    return plain, spans


def infer_slots_from_spans(spans: list[EntitySpan], *, meta: dict[str, str]) -> dict[str, Any]:
    slots = empty_canonical_slots()
    heads = {s.canonical for s in spans if s.label == "HEAD" and s.canonical is not None}
    grades = {s.canonical for s in spans if s.label == "GRADE" and s.canonical is not None}
    threads = {s.canonical for s in spans if s.label == "THREAD" and s.canonical is not None}
    lengths = {s.canonical for s in spans if s.label == "LENGTH" and s.canonical is not None}
    refs = [s.canonical for s in spans if s.label == "CLIENT_REF" and s.canonical is not None]
    qtys = [s.canonical for s in spans if s.label == "QTY" and s.canonical is not None]
    boxes = [s.canonical for s in spans if s.label == "BOX_QTY" and s.canonical is not None]
    packs = [s.canonical for s in spans if s.label == "UNITS_PER_BOX" and s.canonical is not None]
    units = [s.canonical for s in spans if s.label == "UNIT" and s.canonical is not None]

    if len(heads) == 1:
        slots["head"] = next(iter(heads))
    if len(grades) == 1:
        slots["grade"] = next(iter(grades))
    if len(threads) == 1:
        slots["thread_mm"] = next(iter(threads))
    if len(lengths) == 1:
        slots["length_mm"] = next(iter(lengths))
    if len(refs) == 1:
        slots["client_ref"] = refs[0]
    if boxes:
        slots["boxes_requested"] = boxes[0]
    if packs:
        slots["units_per_box"] = packs[0]
    if units:
        slots["unit"] = units[0]

    has_unit_conflict = "unit_conflict" in meta.get("flags", "")
    if has_unit_conflict:
        slots["requested"] = None
    elif qtys:
        slots["requested"] = qtys[0]
    elif boxes and packs:
        slots["requested"] = int(boxes[0]) * int(packs[0])

    return slots


def parse_lines_file(content: str, split: str) -> list[RfqExample]:
    blocks = re.split(r"\r?\n\s*\r?\n", content.strip())
    examples: list[RfqExample] = []

    for block_idx, block in enumerate(blocks, start=1):
        meta: dict[str, str] = {}
        body_lines: list[str] = []
        for raw_line in block.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#"):
                hdr = line[1:].strip()
                if ":" in hdr:
                    k, v = hdr.split(":", 1)
                    meta[k.strip().lower()] = v.strip()
            else:
                body_lines.append(line)
        if not body_lines:
            continue
        if len(body_lines) > 1:
            raise ValueError(
                f"Block {block_idx} contains multiple body lines; separate with blank line."
            )

        plain, spans = parse_inline_line(body_lines[0])
        ex_id = meta.get("id") or f"GOLD-{len(examples) + 1:04d}"
        slices = [s.strip() for s in meta.get("slices", "clean").split(",") if s.strip()]
        flags = {f.strip().lower() for f in meta.get("flags", "").split(",") if f.strip()}
        slots = infer_slots_from_spans(spans, meta=meta)

        ex = RfqExample(
            id=ex_id,
            split=split,
            text=plain,
            spans=spans,
            slots=slots,
            slices=slices,
            template_family_id=meta.get("family", f"manual_{ex_id}"),
            has_stainless_ambig=any(s.label == "MATERIAL_AMBIG" for s in spans),
            has_conflict="conflict" in flags,
            has_unit_conflict="unit_conflict" in flags,
            has_ambiguous_box="ambiguous_box" in flags
            or (slots["boxes_requested"] is not None and slots["units_per_box"] is None),
            has_negation=any(s.label == "NEGATED_ATTR" for s in spans),
            has_multiple_items="multi_item" in flags,
            customer_id=meta.get("customer") or None,
            expected_route=meta.get("route") or None,
            expected_sku=meta.get("sku") or None,
            ranking_target_sku=meta.get("ranking_target_sku") or None,
        )
        ex.validate()
        examples.append(ex)

    return examples


def parse_emails_file(content: str, split: str) -> list[EmailExample]:
    intent_alias = {
        "ITEM": "ITEM_LINE",
        "ITEM_LINE": "ITEM_LINE",
        "META": "CONTEXT_META",
        "CONTEXT_META": "CONTEXT_META",
        "NOISE": "NON_ITEM_NOISE",
        "NON_ITEM_NOISE": "NON_ITEM_NOISE",
    }
    emails: list[EmailExample] = []
    cur_id: str | None = None
    cur_lines: list[EmailLineRecord] = []

    def _flush() -> None:
        nonlocal cur_id, cur_lines
        if cur_id is not None and cur_lines:
            emails.append(
                EmailExample(
                    id=cur_id,
                    split=split,
                    template_family_id=f"manual_{cur_id}",
                    lines=list(cur_lines),
                )
            )
        cur_id = None
        cur_lines = []

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^===\s*EMAIL\s+(\S+)\s*===$", line)
        if m:
            _flush()
            cur_id = m.group(1)
            continue
        if "|" not in line:
            raise ValueError(f"Expected INTENT|text line, got: {line!r}")
        tag_raw, text = line.split("|", 1)
        intent = intent_alias.get(tag_raw.strip().upper())
        if intent not in LINE_INTENTS:
            raise ValueError(f"Unknown email intent tag {tag_raw!r}")
        if cur_id is None:
            cur_id = f"GOLD-EM-{len(emails) + 1:03d}"
        cur_lines.append(
            EmailLineRecord(line_no=len(cur_lines) + 1, text=text.strip(), intent=intent)
        )  # type: ignore[arg-type]

    _flush()
    return emails


def main() -> int:
    parser = argparse.ArgumentParser(description="Compile inline-markup gold files to JSONL.")
    parser.add_argument("--mode", choices=("line", "email"), default="line")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--split", type=str, default="gold_test_manual")
    parser.add_argument("--write-sha256", action="store_true")
    args = parser.parse_args()

    raw = args.input.read_text(encoding="utf-8")
    if args.mode == "line":
        rows = parse_lines_file(raw, args.split)
    else:
        rows = parse_emails_file(raw, args.split)

    write_jsonl(args.output, [r.to_dict() for r in rows])
    digest = hashlib.sha256(args.output.read_bytes()).hexdigest()
    if args.write_sha256:
        args.output.with_suffix(".sha256").write_text(
            f"{digest}  {args.output.name}\n", encoding="utf-8"
        )
    print(json.dumps({"output": str(args.output), "count": len(rows), "sha256": digest}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
