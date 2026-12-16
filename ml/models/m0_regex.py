"""M0 Baseline: frozen v1.0 deterministic regex extractor wrapped as `PredictionRecord`."""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.extraction.rules import extract_line_attributes  # noqa: E402
from ml.models.base import PredictionRecord  # noqa: E402
from ml.postprocess import normalize_client_ref_span  # noqa: E402
from ml.schema import EntitySpan, empty_canonical_slots, unicode_pretokenize  # noqa: E402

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
    "vis": "PIECE",
    "box": "BOX",
    "boxes": "BOX",
    "boite": "BOX",
    "boites": "BOX",
    "boîte": "BOX",
    "boîtes": "BOX",
}


class RegexBaselinePredictor:
    """Frozen v1.0 regex + dictionary baseline (`M0`) — never modified to chase v2 slices."""

    name: str = "m0_regex"
    artifact_size_mb: float = 0.0

    def predict_one(self, text: str) -> PredictionRecord:
        t0 = time.perf_counter()
        ext = extract_line_attributes(text)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        tokens = unicode_pretokenize(text)
        valid_starts = {tok.start for tok in tokens}
        valid_ends = {tok.end for tok in tokens}

        spans: list[EntitySpan] = []
        slots = empty_canonical_slots()
        confidences: dict[str, float] = {}

        def _add_bounds(start: int, end: int, label: str, canonical: Any) -> None:
            while start < end and text[start].isspace():
                start += 1
            while end > start and text[end - 1].isspace():
                end -= 1
            if start >= end or start not in valid_starts or end not in valid_ends:
                return
            for sp in spans:
                if not (end <= sp.start or start >= sp.end):
                    return
            spans.append(EntitySpan(label, start, end, text[start:end], canonical, confidence=1.0))

        if ext.client_ref is not None:
            norm_ref = normalize_client_ref_span(ext.client_ref.value)
            slots["client_ref"] = norm_ref
            confidences["client_ref"] = 1.0
            _add_bounds(ext.client_ref.start, ext.client_ref.end, "CLIENT_REF", norm_ref)
        if ext.head is not None and not ext.conflicting_heads:
            slots["head"] = ext.head.value
            confidences["head"] = 1.0
            _add_bounds(ext.head.start, ext.head.end, "HEAD", ext.head.value)
        if ext.thread_mm is not None and not ext.conflicting_threads:
            slots["thread_mm"] = int(ext.thread_mm.value)
            confidences["thread_mm"] = 1.0
            st, en = ext.thread_mm.start, ext.thread_mm.end
            if ext.length_mm is not None and en > ext.length_mm.start:
                en = ext.length_mm.start
            while en > st and text[en - 1] in "xX×-–— ":
                en -= 1
            _add_bounds(st, en, "THREAD", int(ext.thread_mm.value))
        if ext.length_mm is not None and not ext.conflicting_lengths:
            slots["length_mm"] = int(ext.length_mm.value)
            confidences["length_mm"] = 1.0
            st, en = ext.length_mm.start, ext.length_mm.end
            while st < en and text[st] in "xX×-–— ":
                st += 1
            _add_bounds(st, en, "LENGTH", int(ext.length_mm.value))
        if ext.grade is not None and not ext.conflicting_grades:
            slots["grade"] = ext.grade.value
            confidences["grade"] = 1.0
            st, en = ext.grade.start, ext.grade.end
            m_g = re.search(rf"\b{re.escape(ext.grade.value)}\b", text[st:en], flags=re.IGNORECASE)
            if m_g:
                _add_bounds(st + m_g.start(), st + m_g.end(), "GRADE", ext.grade.value)
            else:
                _add_bounds(st, en, "GRADE", ext.grade.value)
        if ext.boxes_requested is not None:
            val = int(ext.boxes_requested.value)
            slots["boxes_requested"] = val
            confidences["boxes_requested"] = 1.0
            st, en = ext.boxes_requested.start, ext.boxes_requested.end
            m_b = re.search(r"\d+", text[st:en])
            if m_b:
                _add_bounds(st + m_b.start(), st + m_b.end(), "BOX_QTY", val)
        if ext.units_per_box is not None:
            val = int(ext.units_per_box.value)
            slots["units_per_box"] = val
            confidences["units_per_box"] = 1.0
            st, en = ext.units_per_box.start, ext.units_per_box.end
            m_p = re.search(rf"\b{val}\b", text[st:en])
            if m_p:
                _add_bounds(st + m_p.start(), st + m_p.end(), "UNITS_PER_BOX", val)
        if ext.requested is not None and not ext.unit_conflict:
            val = int(ext.requested.value)
            slots["requested"] = val
            confidences["requested"] = 1.0
            if ext.requested.method != "computed_from_boxes":
                st, en = ext.requested.start, ext.requested.end
                m_q = re.search(r"\d+(?:[\s\u00a0.]\d{3})*", text[st:en])
                if m_q:
                    _add_bounds(st + m_q.start(), st + m_q.end(), "QTY", val)
        if ext.unit is not None:
            st, en = ext.unit.start, ext.unit.end
            m_u = re.search(r"[A-Za-zÀ-ÿ]+", text[st:en])
            u_surf = m_u.group(0) if m_u else text[st:en].strip()
            norm_u = _UNIT_MAP.get(ext.unit.value.lower().strip()) or _UNIT_MAP.get(u_surf.lower())
            if norm_u is None:
                low_u = f"{ext.unit.value} {u_surf}".lower()
                norm_u = "BOX" if "boit" in low_u or "boît" in low_u or "box" in low_u else "PIECE"
            slots["unit"] = norm_u
            confidences["unit"] = 1.0
            if m_u:
                _add_bounds(st + m_u.start(), st + m_u.end(), "UNIT", norm_u)

        has_ambig = bool(ext.stainless_mentioned and ext.grade is None)
        if has_ambig:
            idx = text.lower().find("inox")
            if idx != -1:
                en = idx + 4
                while en < len(text) and text[en].isalpha():
                    en += 1
                _add_bounds(idx, en, "MATERIAL_AMBIG", None)

        spans.sort(key=lambda s: (s.start, s.end))
        has_conflict = bool(
            ext.conflicting_heads
            or ext.conflicting_threads
            or ext.conflicting_lengths
            or ext.conflicting_grades
            or ext.extra_client_refs
        )
        return PredictionRecord(
            text=text,
            spans=spans,
            slots=slots,
            raw_slots=dict(slots),
            confidences=confidences,
            has_stainless_ambig=has_ambig,
            has_conflict=has_conflict,
            has_unit_conflict=bool(ext.unit_conflict),
            has_ambiguous_box=bool(ext.ambiguous_box_unit),
            has_negation=False,
            latency_ms=elapsed_ms,
        )
