"""Self-contained CPU inference runtime for DevisMatch AI v2.0.

Zero imports from `ml/`, `torch`, `transformers`, or any external LLM SDK so the
FastAPI Docker image remains lean (~420 MB) and strictly isolated from training
code and sealed holdout datasets.

Supports:
- `RegexLineExtractor` (`baseline_regex`, frozen v1.0 baseline)
- `CrfLineExtractor` (`ai_crf`, M1 pycrfsuite + TF-IDF canonicalizer)
- `OnnxBiLstmCrfLineExtractor` (`ai_bilstm_crf`, M2 custom PyTorch -> ONNX)
- `OnnxTransformerMtlLineExtractor` (`ai_camembert`, `ai_camembert_calibrated`, M3/M4)
- `LocalIntentClassifier` (Stage 1 contextual email line intent filter)
- `LocalBiEncoderReranker` (Stage 3 ONNX semantic candidate reranker)
- `ModelRegistry` (lazy loading, SHA-256 verification against `manifest.json`)
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import numpy as np

from app.extraction.normalize import normalize_french_text
from app.extraction.rules import extract_line_attributes
from app.extraction.schemas import (
    ExtractedField,
    ExtractionMethod,
    ExtractionResult,
    InvalidQuantity,
)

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
BIOES_LABELS: tuple[str, ...] = ("O",) + tuple(
    f"{p}-{e}" for e in ENTITY_TYPES for p in ("B", "I", "E", "S")
)
ID2LABEL: dict[int, str] = {i: lbl for i, lbl in enumerate(BIOES_LABELS)}
HEAD_CLASSES: tuple[str, ...] = ("NONE", "CHC", "TH", "FHC")
GRADE_CLASSES: tuple[str, ...] = ("NONE", "A2", "A4")
UNIT_CLASSES: tuple[str, ...] = ("NONE", "PIECE", "BOX")
NEG_INF = -1e4

_UNITS = {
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
_TENS = {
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
_BULLET_RE = re.compile(r"^(?:[-•*—]+|\d+[.)])\s+")

LABEL_TO_SLOT = {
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


@dataclass(frozen=True, slots=True)
class TokenSpan:
    text: str
    start: int
    end: int
    kind: Literal["L", "D", "P"]


@dataclass(frozen=True)
class RawSpan:
    label: str
    start: int
    end: int
    text: str
    canonical: str | int | None = None
    confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "canonical": self.canonical,
            "confidence": round(float(self.confidence), 6) if self.confidence is not None else None,
        }


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _char_kind(ch: str) -> Literal["W", "L", "M", "D", "P"]:
    if ch.isspace():
        return "W"
    cat = unicodedata.category(ch)
    if cat == "Nd":
        return "D"
    major = cat[0]
    if major in ("L", "M"):
        return major  # type: ignore[return-value]
    if major == "Z":
        return "W"
    return "P"


def unicode_pretokenize(text: str) -> list[TokenSpan]:
    """Generic Unicode-boundary pre-tokenizer (matches `ml/schema.py` identically)."""
    tokens: list[TokenSpan] = []
    n = len(text)
    i = 0
    while i < n:
        kind = _char_kind(text[i])
        if kind == "W":
            i += 1
            continue
        if kind == "P":
            tokens.append(TokenSpan(text[i], i, i + 1, "P"))
            i += 1
            continue
        if kind == "D":
            j = i + 1
            while j < n and _char_kind(text[j]) == "D":
                j += 1
            tokens.append(TokenSpan(text[i:j], i, j, "D"))
            i = j
            continue
        j = i + 1
        while j < n and _char_kind(text[j]) in ("L", "M"):
            j += 1
        tokens.append(TokenSpan(text[i:j], i, j, "L"))
        i = j
    return tokens


def parse_french_int(span_text: str) -> int | None:
    if not span_text or not span_text.strip():
        return None
    m_th = _THOUSANDS_RE.search(span_text)
    if m_th:
        return int(re.sub(r"[\s\u00a0.]", "", m_th.group(0)))
    m_int = _PLAIN_INT_RE.search(span_text)
    if m_int:
        return int(m_int.group(0))
    cleaned = _strip_accents(span_text).lower().replace("-", " ")
    toks = [t for t in re.findall(r"[a-z]+", cleaned) if t != "et"]
    total = current = 0
    matched = False
    i = 0
    while i < len(toks):
        tok = toks[i]
        if tok == "quatre" and i + 1 < len(toks) and toks[i + 1] in ("vingt", "vingts"):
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
            if matched:
                break
            return None
        i += 1
    return total + current if matched else None


def normalize_ref(span_text: str) -> str | None:
    alnum = "".join(ch for ch in _strip_accents(span_text).upper() if ch.isalnum())
    return alnum or None


def _logsumexp(arr: np.ndarray, axis: int = -1) -> np.ndarray:
    mv = np.max(arr, axis=axis, keepdims=True)
    safe = np.where(np.isfinite(mv), mv, 0.0)
    return np.squeeze(
        safe + np.log(np.sum(np.exp(arr - safe), axis=axis, keepdims=True)), axis=axis
    )


def crf_viterbi_and_marginals(
    emissions: np.ndarray,
    transitions: np.ndarray,
    start_transitions: np.ndarray,
    end_transitions: np.ndarray,
    *,
    temperature: float = 1.0,
) -> tuple[list[int], np.ndarray]:
    t_len, num_tags = emissions.shape
    if t_len == 0:
        return [], np.zeros((0, num_tags), dtype=np.float64)
    inv_t = 1.0 / max(float(temperature), 1e-4)
    em = emissions.astype(np.float64) * inv_t
    tr = np.where(transitions <= NEG_INF * 0.5, -1e9, transitions.astype(np.float64) * inv_t)
    st = np.where(
        start_transitions <= NEG_INF * 0.5, -1e9, start_transitions.astype(np.float64) * inv_t
    )
    en = np.where(
        end_transitions <= NEG_INF * 0.5, -1e9, end_transitions.astype(np.float64) * inv_t
    )

    score = st + em[0]
    bps: list[np.ndarray] = []
    for t in range(1, t_len):
        cand = score[:, None] + tr
        prev = np.argmax(cand, axis=0)
        score = cand[prev, np.arange(num_tags)] + em[t]
        bps.append(prev)
    last = int(np.argmax(score + en))
    path = [last]
    for bp in reversed(bps):
        last = int(bp[last])
        path.append(last)
    path.reverse()

    alpha = np.empty((t_len, num_tags), dtype=np.float64)
    alpha[0] = st + em[0]
    for t in range(1, t_len):
        alpha[t] = _logsumexp(alpha[t - 1, :, None] + tr, axis=0) + em[t]
    log_z = float(_logsumexp(alpha[-1] + en, axis=0))

    beta = np.empty((t_len, num_tags), dtype=np.float64)
    beta[-1] = en
    for t in range(t_len - 2, -1, -1):
        beta[t] = _logsumexp(tr + em[t + 1, None, :] + beta[t + 1, None, :], axis=1)

    marg = np.exp(np.clip(alpha + beta - log_z, -40.0, 0.0))
    rs = marg.sum(axis=1, keepdims=True)
    marg = np.where(rs > 0, marg / rs, 1.0 / num_tags)
    return path, marg


def _bioes_to_spans(tokens: list[TokenSpan], tags: list[str], text: str) -> list[RawSpan]:
    spans: list[RawSpan] = []
    cur_lbl: str | None = None
    cur_i: int | None = None

    def _flush(end_i: int) -> None:
        nonlocal cur_lbl, cur_i
        if cur_lbl is not None and cur_i is not None:
            cs, ce = tokens[cur_i].start, tokens[end_i].end
            spans.append(RawSpan(cur_lbl, cs, ce, text[cs:ce]))
        cur_lbl = None
        cur_i = None

    for idx, tag in enumerate(tags):
        if tag == "O":
            _flush(idx - 1)
            continue
        p, ent = tag.split("-", 1)
        if p == "S":
            _flush(idx - 1)
            tok = tokens[idx]
            spans.append(RawSpan(ent, tok.start, tok.end, text[tok.start : tok.end]))
        elif p == "B":
            _flush(idx - 1)
            cur_lbl, cur_i = ent, idx
        elif p == "I":
            if cur_lbl != ent:
                _flush(idx - 1)
                cur_lbl, cur_i = ent, idx
        elif p == "E":
            if cur_lbl == ent and cur_i is not None:
                _flush(idx)
            else:
                _flush(idx - 1)
                tok = tokens[idx]
                spans.append(RawSpan(ent, tok.start, tok.end, text[tok.start : tok.end]))
    _flush(len(tokens) - 1)
    return spans


def _softmax(logits: np.ndarray, temp: float = 1.0) -> np.ndarray:
    s = logits.astype(np.float64) / max(float(temp), 1e-4)
    s -= np.max(s)
    e = np.exp(s)
    return e / np.sum(e)


def _align_first_subwords(
    word_ids: list[int | None], n_words: int, max_w: int
) -> tuple[list[int], int]:
    limit = min(n_words, max_w)
    first: dict[int, int] = {}
    for pos, wid in enumerate(word_ids):
        if wid is not None and 0 <= wid < limit and wid not in first:
            first[wid] = pos
    active = 0
    while active < limit and active in first:
        active += 1
    return [first[i] for i in range(active)], active


def spans_to_extraction_result(
    text: str,
    spans: list[RawSpan],
    *,
    method: ExtractionMethod,
    thresholds: dict[str, float] | None = None,
) -> tuple[ExtractionResult, list[dict[str, Any]], list[str]]:
    """Convert raw predicted spans into `ExtractionResult` + abstained suggestions."""
    norm = normalize_french_text(text).normalized
    res = ExtractionResult(original_text=text, normalized_text=norm)
    suggestions: list[dict[str, Any]] = []
    abstained_fields: list[str] = []
    thr_map = thresholds or {}
    accepted: dict[str, list[tuple[RawSpan, Any]]] = {}

    for sp in spans:
        if sp.label == "MATERIAL_AMBIG":
            res.stainless_mentioned = True
            res.ambiguous_material_spans.append(sp.to_dict())
            continue
        if sp.label == "NEGATED_ATTR":
            res.negated_spans.append(sp.to_dict())
            continue
        slot = LABEL_TO_SLOT.get(sp.label)
        if slot is None:
            continue

        val: Any = None
        if sp.label == "CLIENT_REF":
            if re.fullmatch(r"m\s*\d+\s*-\s*\d+", sp.text.strip(), flags=re.IGNORECASE):
                suggestions.append(
                    {
                        "field": slot,
                        "proposed_value": sp.text,
                        "quote": sp.text,
                        "confidence": sp.confidence,
                        "rejection_reason": "client_ref_looks_like_metric_dimension",
                    }
                )
                continue
            val = normalize_ref(sp.text)
        elif sp.label in ("HEAD", "GRADE", "UNIT"):
            val = sp.canonical if sp.canonical != "NONE" else None
        elif sp.label in ("THREAD", "LENGTH", "QTY", "BOX_QTY", "UNITS_PER_BOX"):
            val = parse_french_int(sp.text)
            if sp.label in ("QTY", "BOX_QTY", "UNITS_PER_BOX") and val is not None and val <= 0:
                res.invalid_quantities.append(
                    InvalidQuantity(
                        raw_value=int(val),
                        source_text=sp.text,
                        start=sp.start,
                        end=sp.end,
                        reason="non_positive_quantity",
                    )
                )
                continue
            if sp.label in ("THREAD", "LENGTH") and val is not None and val <= 0:
                continue

        if val is None:
            continue

        min_c = thr_map.get(slot)
        if min_c is not None and sp.confidence is not None and sp.confidence < min_c:
            abstained_fields.append(slot)
            suggestions.append(
                {
                    "field": slot,
                    "proposed_value": val,
                    "quote": sp.text,
                    "start": sp.start,
                    "end": sp.end,
                    "confidence": round(float(sp.confidence), 6),
                    "threshold": round(float(min_c), 6),
                    "rejection_reason": "low_calibrated_confidence",
                }
            )
            continue
        accepted.setdefault(sp.label, []).append((sp, val))

    def _mk(sp: RawSpan, val: Any, m: ExtractionMethod = method) -> ExtractedField[Any]:
        return ExtractedField(
            value=val,
            source_text=sp.text,
            start=sp.start,
            end=sp.end,
            method=m,
            confidence=round(float(sp.confidence), 6) if sp.confidence is not None else None,
        )

    def _assign_unique(label: str, attr: str, conflict_attr: str) -> None:
        items = accepted.get(label)
        if not items:
            return
        distinct = {v for _, v in items}
        if len(distinct) > 1:
            setattr(res, conflict_attr, [_mk(sp, v) for sp, v in items])
            return
        setattr(res, attr, _mk(items[0][0], items[0][1]))

    _assign_unique("HEAD", "head", "conflicting_heads")
    _assign_unique("THREAD", "thread_mm", "conflicting_threads")
    _assign_unique("LENGTH", "length_mm", "conflicting_lengths")
    _assign_unique("GRADE", "grade", "conflicting_grades")

    ref_items = accepted.get("CLIENT_REF", [])
    if ref_items:
        res.client_ref = _mk(ref_items[0][0], ref_items[0][1])
        seen_r = {ref_items[0][1]}
        for sp, v in ref_items[1:]:
            if v not in seen_r:
                res.extra_client_refs.append(_mk(sp, v))
                seen_r.add(v)

    u_items = accepted.get("UNIT", [])
    if u_items:
        box_u = next((it for it in u_items if it[1] == "BOX"), None)
        chosen = box_u if box_u and accepted.get("BOX_QTY") else u_items[0]
        res.unit = _mk(chosen[0], "box" if chosen[1] == "BOX" else "piece")

    b_items = accepted.get("BOX_QTY", [])
    p_items = accepted.get("UNITS_PER_BOX", [])
    q_items = accepted.get("QTY", [])

    boxes_val = packs_val = qty_val = None
    if b_items and len({v for _, v in b_items}) == 1:
        boxes_val = int(b_items[0][1])
        res.boxes_requested = _mk(b_items[0][0], boxes_val)
    if p_items and len({v for _, v in p_items}) == 1:
        packs_val = int(p_items[0][1])
        res.units_per_box = _mk(p_items[0][0], packs_val)
    if q_items:
        if len({v for _, v in q_items}) == 1:
            qty_val = int(q_items[0][1])
        else:
            res.unit_conflict = True
            res.unit_conflict_detail = "Multiple distinct quantities detected on the same line."

    if boxes_val is not None and packs_val is not None:
        computed = boxes_val * packs_val
        if qty_val is not None and qty_val != computed:
            res.unit_conflict = True
            res.unit_conflict_detail = (
                f"{boxes_val} boxes x {packs_val} = {computed} conflicts with {qty_val} pieces."
            )
            res.unit = _mk(b_items[0][0], "box")
        else:
            bc = b_items[0][0].confidence
            pc = p_items[0][0].confidence
            c_min = min(bc, pc) if (bc is not None and pc is not None) else (bc or pc)
            res.requested = ExtractedField(
                value=computed,
                source_text=f"{boxes_val}x{packs_val}",
                start=b_items[0][0].start,
                end=p_items[0][0].end,
                method="computed_from_boxes",
                confidence=round(float(c_min), 6) if c_min is not None else None,
            )
    elif boxes_val is not None and packs_val is None:
        if qty_val is not None:
            res.requested = _mk(q_items[0][0], qty_val)
        else:
            res.ambiguous_box_unit = True
    elif qty_val is not None and not res.unit_conflict:
        res.requested = _mk(q_items[0][0], qty_val)

    return res, suggestions, sorted(set(abstained_fields))


@dataclass
class LineExtractionOutput:
    extraction: ExtractionResult
    suggestions: list[dict[str, Any]] = field(default_factory=list)
    trace: dict[str, Any] = field(default_factory=dict)


class LineExtractor(Protocol):
    config_name: str
    model_name: str
    model_family: str
    artifact_sha256: str | None
    calibration_version: str | None

    def extract(self, request_fr: str) -> LineExtractionOutput: ...


class RegexLineExtractor:
    """Frozen v1.0 deterministic regex extractor (`baseline_regex`)."""

    config_name = "baseline_regex"
    model_name = "m0_regex"
    model_family = "regex"
    artifact_sha256 = None
    calibration_version = None

    def extract(self, request_fr: str) -> LineExtractionOutput:
        t0 = time.perf_counter()
        ext = extract_line_attributes(request_fr)
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return LineExtractionOutput(
            extraction=ext,
            suggestions=[],
            trace={
                "status": "ok",
                "model": self.model_name,
                "model_family": self.model_family,
                "artifact_sha256": None,
                "calibration_version": None,
                "is_real_call": False,
                "latency_ms": ms,
                "abstained_fields": [],
                "raw_spans": ext.evidence_list(),
            },
        )


def _word_shape(text: str) -> str:
    return "".join(
        "d" if c.isdigit() else ("X" if c.isupper() else "x") if c.isalpha() else c
        for c in text[:16]
    )


def _crf_sent_features(tokens: list[TokenSpan], raw_len: int) -> list[dict[str, Any]]:
    out = []
    n = len(tokens)
    for i, tok in enumerate(tokens):
        w = tok.text
        wl = w.lower()
        wa = _strip_accents(wl)
        f: dict[str, Any] = {
            "bias": 1.0,
            "w.lower": wl,
            "w.ascii": wa,
            "w.kind": tok.kind,
            "w.len": min(len(w), 12),
            "w.isupper": w.isupper(),
            "w.istitle": w.istitle(),
            "w.isdigit": w.isdigit(),
            "w.shape": _word_shape(w),
            "w.pre1": wa[:1],
            "w.pre2": wa[:2],
            "w.pre3": wa[:3],
            "w.suf1": wa[-1:],
            "w.suf2": wa[-2:],
            "w.suf3": wa[-3:],
            "w.suf4": wa[-4:],
            "pos.rel": round(i / max(n - 1, 1), 1),
            "char.end": tok.end == raw_len,
        }
        if tok.kind == "D":
            f["d.len"] = len(w)
        for off in (-2, -1, 1, 2):
            j = i + off
            tag = f"p{off}"
            if 0 <= j < n:
                nt = tokens[j]
                nwa = _strip_accents(nt.text.lower())
                f[f"{tag}.ascii"] = nwa
                f[f"{tag}.kind"] = nt.kind
                f[f"{tag}.shape"] = _word_shape(nt.text)
                if abs(off) == 1:
                    gap = nt.start - tok.end if off == 1 else tok.start - nt.end
                    f[f"{tag}.glued"] = gap == 0
                    f[f"{tag}.bigram"] = f"{wa}_{nwa}" if off == 1 else f"{nwa}_{wa}"
            else:
                f[f"{tag}.BOS_EOS"] = "BOS" if j < 0 else "EOS"
        out.append(f)
    return out


class CrfLineExtractor:
    """Self-hosted `M1` Linear-Chain CRF + char-ngram TF-IDF canonicalizer."""

    config_name = "ai_crf"
    model_family = "crf"
    calibration_version = None

    def __init__(self, bundle_dir: Path) -> None:
        import joblib
        import pycrfsuite

        self.bundle_dir = bundle_dir
        self.manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        self.model_name = str(self.manifest.get("model_name", "m1_crf"))
        self.artifact_sha256 = (self.manifest.get("files") or {}).get("crf.crfsuite")
        self.tagger = pycrfsuite.Tagger()
        self.tagger.open(str(bundle_dir / "crf.crfsuite"))
        self.canonicalizers = joblib.load(bundle_dir / "canonicalizers.joblib")

    def extract(self, request_fr: str) -> LineExtractionOutput:
        t0 = time.perf_counter()
        tokens = unicode_pretokenize(request_fr)
        if not tokens:
            res = ExtractionResult(original_text=request_fr, normalized_text="")
            return LineExtractionOutput(
                res, [], {"status": "ok", "model": self.model_name, "latency_ms": 0.0}
            )
        feats = _crf_sent_features(tokens, len(request_fr))
        self.tagger.set(feats)
        tags = self.tagger.tag()
        marginals = [float(self.tagger.marginal(tag, i)) for i, tag in enumerate(tags)]
        raw_spans = _bioes_to_spans(tokens, tags, request_fr)
        s2i = {tok.start: i for i, tok in enumerate(tokens)}
        e2i = {tok.end: i for i, tok in enumerate(tokens)}
        enriched: list[RawSpan] = []
        for sp in raw_spans:
            i0, i1 = s2i[sp.start], e2i[sp.end]
            probs = [max(marginals[k], 1e-6) for k in range(i0, i1 + 1)]
            conf = math.exp(sum(math.log(p) for p in probs) / len(probs))
            canon = None
            if sp.label in self.canonicalizers:
                pipe = self.canonicalizers[sp.label]
                pv = pipe.predict_proba([_strip_accents(sp.text.lower())])[0]
                bi = int(pv.argmax())
                canon = str(pipe.classes_[bi])
                conf *= float(pv[bi])
            enriched.append(RawSpan(sp.label, sp.start, sp.end, sp.text, canon, round(conf, 6)))
        ext, sugg, abst = spans_to_extraction_result(request_fr, enriched, method="crf")
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return LineExtractionOutput(
            extraction=ext,
            suggestions=sugg,
            trace={
                "status": "ok",
                "model": self.model_name,
                "model_family": self.model_family,
                "artifact_sha256": self.artifact_sha256,
                "calibration_version": None,
                "is_real_call": True,
                "latency_ms": ms,
                "abstained_fields": abst,
                "raw_spans": [s.to_dict() for s in enriched],
            },
        )


def _decode_onnx_spans(
    text: str,
    tokens: list[TokenSpan],
    emissions: np.ndarray,
    hidden: np.ndarray,
    crf_params: dict[str, np.ndarray],
    span_heads: dict[str, np.ndarray],
    calibration: dict[str, Any] | None,
    apply_calibration: bool,
) -> tuple[list[RawSpan], dict[str, float] | None, float]:
    crf_t = 1.0
    h_temps = {"HEAD": 1.0, "GRADE": 1.0, "UNIT": 1.0}
    thresholds = None
    if apply_calibration and calibration:
        crf_t = float(calibration.get("crf_temperature", 1.0))
        for k in ("HEAD", "GRADE", "UNIT"):
            h_temps[k] = float(calibration.get("head_temperatures", {}).get(k, 1.0))
        thresholds = {k: float(v) for k, v in (calibration.get("thresholds") or {}).items()}
    tag_ids, marginals = crf_viterbi_and_marginals(
        emissions,
        crf_params["transitions"],
        crf_params["start_transitions"],
        crf_params["end_transitions"],
        temperature=crf_t,
    )
    tags = [ID2LABEL[int(tid)] for tid in tag_ids]
    raw_spans = _bioes_to_spans(tokens, tags, text)
    s2i = {tok.start: i for i, tok in enumerate(tokens)}
    e2i = {tok.end: i for i, tok in enumerate(tokens)}
    meta = {
        "HEAD": ("head_w", "head_b", HEAD_CLASSES),
        "GRADE": ("grade_w", "grade_b", GRADE_CLASSES),
        "UNIT": ("unit_w", "unit_b", UNIT_CLASSES),
    }
    enriched: list[RawSpan] = []
    for sp in raw_spans:
        i0, i1 = s2i[sp.start], e2i[sp.end]
        probs = [max(float(marginals[k, tag_ids[k]]), 1e-6) for k in range(i0, i1 + 1)]
        conf = math.exp(sum(math.log(p) for p in probs) / len(probs))
        canon = None
        if sp.label in meta:
            wk, bk, classes = meta[sp.label]
            pooled = hidden[i0 : i1 + 1].mean(axis=0).astype(np.float32)
            pv = _softmax(pooled @ span_heads[wk].T + span_heads[bk], temp=h_temps[sp.label])
            bi = int(np.argmax(pv))
            canon = classes[bi]
            conf *= float(pv[bi])
        enriched.append(RawSpan(sp.label, sp.start, sp.end, sp.text, canon, round(conf, 6)))
    return enriched, thresholds, crf_t


def _ort_session(path: Path) -> Any:
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.inter_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])


class OnnxBiLstmCrfLineExtractor:
    """Self-hosted `M2` (`Char-CNN + BiLSTM-CRF` trained from scratch -> ONNX CPU)."""

    config_name = "ai_bilstm_crf"
    model_family = "bilstm_crf"

    def __init__(self, bundle_dir: Path, *, apply_calibration: bool = False) -> None:
        self.bundle_dir = bundle_dir
        self.apply_calibration = apply_calibration
        self.manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        self.model_name = str(self.manifest.get("model_name", "m2_bilstm_crf"))
        int8 = bundle_dir / "model_int8.onnx"
        onnx_path = int8 if int8.is_file() else bundle_dir / "model.onnx"
        self.onnx_file = onnx_path.name
        self.artifact_sha256 = (self.manifest.get("files") or {}).get(onnx_path.name)
        vocab = json.loads((bundle_dir / "vocab.json").read_text(encoding="utf-8"))
        self.word2id: dict[str, int] = vocab["word2id"]
        self.char2id: dict[str, int] = vocab["char2id"]
        self.max_word_len = int(vocab["max_word_len"])
        self.max_seq_len = int(self.manifest.get("max_seq_len", 128))
        self.session = _ort_session(onnx_path)
        crf_npz = np.load(bundle_dir / "crf_params.npz")
        self.crf_params = {
            k: crf_npz[k] for k in ("transitions", "start_transitions", "end_transitions")
        }
        h_npz = np.load(bundle_dir / "span_heads.npz")
        self.span_heads = {k: h_npz[k] for k in h_npz.files}
        cal_p = bundle_dir / "calibration.json"
        self.calibration = (
            json.loads(cal_p.read_text(encoding="utf-8")) if cal_p.is_file() else None
        )
        self.calibration_version = (
            self.calibration.get("calibration_version")
            if (apply_calibration and self.calibration)
            else None
        )

    def extract(self, request_fr: str) -> LineExtractionOutput:
        t0 = time.perf_counter()
        tokens = unicode_pretokenize(request_fr)[: self.max_seq_len]
        if not tokens:
            res = ExtractionResult(original_text=request_fr, normalized_text="")
            return LineExtractionOutput(
                res, [], {"status": "ok", "model": self.model_name, "latency_ms": 0.0}
            )
        unk_w = self.word2id["<UNK>"]
        pad_c, unk_c = self.char2id["<CPAD>"], self.char2id["<CUNK>"]
        w_ids = [self.word2id.get(_strip_accents(t.text).lower(), unk_w) for t in tokens]
        c_ids = []
        for t in tokens:
            row = [self.char2id.get(ch, unk_c) for ch in t.text[: self.max_word_len]]
            row.extend([pad_c] * (self.max_word_len - len(row)))
            c_ids.append(row)
        em, hid = self.session.run(
            None,
            {
                "word_ids": np.asarray([w_ids], dtype=np.int64),
                "char_ids": np.asarray([c_ids], dtype=np.int64),
            },
        )
        enriched, thresholds, crf_t = _decode_onnx_spans(
            request_fr,
            tokens,
            em[0],
            hid[0],
            self.crf_params,
            self.span_heads,
            self.calibration,
            self.apply_calibration,
        )
        ext, sugg, abst = spans_to_extraction_result(
            request_fr, enriched, method="bilstm_crf", thresholds=thresholds
        )
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return LineExtractionOutput(
            extraction=ext,
            suggestions=sugg,
            trace={
                "status": "ok",
                "model": self.model_name,
                "model_family": self.model_family,
                "artifact_sha256": self.artifact_sha256,
                "calibration_version": self.calibration_version,
                "crf_temperature": crf_t,
                "is_real_call": True,
                "latency_ms": ms,
                "abstained_fields": abst,
                "raw_spans": [s.to_dict() for s in enriched],
            },
        )


class OnnxTransformerMtlLineExtractor:
    """Self-hosted `M3` / `M4` (`CamemBERT-base` + CRF + Multi-Task -> ONNX CPU)."""

    model_family = "transformer_mtl"

    def __init__(self, bundle_dir: Path, *, apply_calibration: bool = False) -> None:
        from tokenizers import Tokenizer

        self.bundle_dir = bundle_dir
        self.apply_calibration = apply_calibration
        self.config_name = "ai_camembert_calibrated" if apply_calibration else "ai_camembert"
        self.manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        base_name = str(self.manifest.get("model_name", "m3_camembert_mtl"))
        self.model_name = "m4_camembert_calibrated" if apply_calibration else base_name
        int8 = bundle_dir / "model_int8.onnx"
        onnx_path = int8 if int8.is_file() else bundle_dir / "model.onnx"
        self.onnx_file = onnx_path.name
        self.artifact_sha256 = (self.manifest.get("files") or {}).get(onnx_path.name)
        self.max_subword_len = int(self.manifest.get("max_subword_len", 160))
        self.max_word_len = int(self.manifest.get("max_word_len", 128))
        self.tokenizer = Tokenizer.from_file(str(bundle_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=self.max_subword_len)
        self.tokenizer.no_padding()
        self.session = _ort_session(onnx_path)
        crf_npz = np.load(bundle_dir / "crf_params.npz")
        self.crf_params = {
            k: crf_npz[k] for k in ("transitions", "start_transitions", "end_transitions")
        }
        h_npz = np.load(bundle_dir / "span_heads.npz")
        self.span_heads = {k: h_npz[k] for k in h_npz.files}
        cal_p = bundle_dir / "calibration.json"
        self.calibration = (
            json.loads(cal_p.read_text(encoding="utf-8")) if cal_p.is_file() else None
        )
        self.calibration_version = (
            self.calibration.get("calibration_version")
            if (apply_calibration and self.calibration)
            else None
        )

    def extract(self, request_fr: str) -> LineExtractionOutput:
        t0 = time.perf_counter()
        tokens = unicode_pretokenize(request_fr)[: self.max_word_len]
        if not tokens:
            res = ExtractionResult(original_text=request_fr, normalized_text="")
            return LineExtractionOutput(
                res, [], {"status": "ok", "model": self.model_name, "latency_ms": 0.0}
            )
        enc = self.tokenizer.encode([t.text for t in tokens], is_pretokenized=True)
        fsw, active = _align_first_subwords(enc.word_ids, len(tokens), self.max_word_len)
        if active == 0:
            res = ExtractionResult(original_text=request_fr, normalized_text="")
            return LineExtractionOutput(
                res, [], {"status": "ok", "model": self.model_name, "latency_ms": 0.0}
            )
        em, hid = self.session.run(
            None,
            {
                "input_ids": np.asarray([enc.ids], dtype=np.int64),
                "attention_mask": np.asarray([enc.attention_mask], dtype=np.int64),
                "first_subword_idx": np.asarray([fsw], dtype=np.int64),
            },
        )
        enriched, thresholds, crf_t = _decode_onnx_spans(
            request_fr,
            tokens[:active],
            em[0],
            hid[0],
            self.crf_params,
            self.span_heads,
            self.calibration,
            self.apply_calibration,
        )
        ext, sugg, abst = spans_to_extraction_result(
            request_fr, enriched, method="transformer_mtl", thresholds=thresholds
        )
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return LineExtractionOutput(
            extraction=ext,
            suggestions=sugg,
            trace={
                "status": "ok",
                "model": self.model_name,
                "model_family": self.model_family,
                "artifact_sha256": self.artifact_sha256,
                "calibration_version": self.calibration_version,
                "crf_temperature": crf_t,
                "is_real_call": True,
                "latency_ms": ms,
                "abstained_fields": abst,
                "raw_spans": [s.to_dict() for s in enriched],
            },
        )


class LocalIntentClassifier:
    """Stage 1 contextual email line intent classifier (`intent_tfidf_v2`)."""

    def __init__(self, bundle_dir: Path) -> None:
        import joblib

        self.manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        blob = joblib.load(bundle_dir / "intent_model.joblib")
        self.word_vec = blob["word_vec"]
        self.char_vec = blob["char_vec"]
        self.clf = blob["clf"]

    def classify(self, lines: list[str]) -> tuple[list[tuple[str, float]], float]:
        from scipy.sparse import csr_matrix, hstack

        t0 = time.perf_counter()
        if not lines:
            return [], 0.0
        n = len(lines)
        ctx = [
            f"PREV {lines[i - 1][:60] if i > 0 else '<BOS>'} || CURR {c} || "
            f"NEXT {lines[i + 1][:60] if i + 1 < n else '<EOS>'}"
            for i, c in enumerate(lines)
        ]
        struct = []
        for i, line in enumerate(lines):
            s = line.strip()
            ln = max(len(s), 1)
            struct.append(
                [
                    i / max(n - 1, 1),
                    min(ln / 120.0, 2.0),
                    sum(ch.isdigit() for ch in s) / ln,
                    sum(ch.isupper() for ch in s) / ln,
                    1.0 if _BULLET_RE.match(s) else 0.0,
                    1.0 if "@" in s else 0.0,
                    1.0 if ":" in s else 0.0,
                    1.0 if "€" in s or "eur" in s.lower() else 0.0,
                    1.0 if i == 0 else 0.0,
                    1.0 if i >= n - 2 else 0.0,
                ]
            )
        x = hstack(
            [
                self.word_vec.transform(ctx),
                self.char_vec.transform([c.lower() for c in lines]),
                csr_matrix(np.asarray(struct, dtype=np.float32)),
            ]
        ).tocsr()
        probs = self.clf.predict_proba(x)
        idx = probs.argmax(axis=1)
        out = [(str(self.clf.classes_[k]), round(float(probs[r, k]), 4)) for r, k in enumerate(idx)]
        return out, round((time.perf_counter() - t0) * 1000.0, 3)


class LocalBiEncoderReranker:
    """Stage 3 semantic bi-encoder scorer with precomputed catalog embeddings."""

    def __init__(self, bundle_dir: Path) -> None:
        from tokenizers import Tokenizer

        self.manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        self.tokenizer = Tokenizer.from_file(str(bundle_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=int(self.manifest.get("max_len", 96)))
        self.tokenizer.enable_padding(pad_id=int(self.manifest.get("pad_token_id", 0)))
        int8 = bundle_dir / "model_int8.onnx"
        self.session = _ort_session(int8 if int8.is_file() else bundle_dir / "model.onnx")
        emb = np.load(bundle_dir / "catalog_embeddings.npz", allow_pickle=False)
        self.sku_to_idx = {str(s): i for i, s in enumerate(emb["skus"].tolist())}
        self.cat_emb = emb["embeddings"].astype(np.float32)

    def _encode_one(self, text: str) -> np.ndarray:
        enc = self.tokenizer.encode(text)
        (out,) = self.session.run(
            None,
            {
                "input_ids": np.asarray([enc.ids], dtype=np.int64),
                "attention_mask": np.asarray([enc.attention_mask], dtype=np.int64),
            },
        )
        return out[0]

    def score_product(self, query_text: str, product: Any) -> float:
        q = self._encode_one(query_text)
        idx = self.sku_to_idx.get(product.sku)
        if idx is not None:
            c = self.cat_emb[idx]
        else:
            pt = (
                f"{product.sku} {product.name_fr} | tête {product.head} | "
                f"M{product.thread_mm}x{product.length_mm} | inox {product.grade}"
            )
            c = self._encode_one(pt)
        # Scale cosine similarity to 0..100 for readable display alongside RapidFuzz scores.
        return round(float(np.dot(q, c)) * 100.0, 2)


def _verify_bundle_checksums(bundle_dir: Path, manifest: dict[str, Any]) -> bool:
    for fname, expected in (manifest.get("files") or {}).items():
        fp = bundle_dir / fname
        if not fp.is_file():
            if fname == "model.onnx" and (bundle_dir / "model_int8.onnx").is_file():
                continue
            return False
        actual = hashlib.sha256(fp.read_bytes()).hexdigest()
        if actual != expected:
            return False
    return True


BUNDLE_SUBDIRS: dict[str, str] = {
    "ai_crf": "m1_crf_v2",
    "ai_bilstm_crf": "m2_bilstm_crf_v2",
    "ai_camembert": "m3_camembert_mtl_v2",
    "ai_camembert_calibrated": "m3_camembert_mtl_v2",
}


class ModelRegistry:
    """Lazy, SHA-256-verified loader for self-hosted model bundles."""

    def __init__(self, root_dir: str | Path | None) -> None:
        self.root = Path(root_dir).resolve() if root_dir else None
        self._regex = RegexLineExtractor()
        self._extractors: dict[str, LineExtractor] = {}
        self._intent: LocalIntentClassifier | None = None
        self._intent_checked = False
        self._reranker: LocalBiEncoderReranker | None = None
        self._reranker_checked = False

    def _bundle_path(self, subdir: str) -> Path | None:
        if self.root is None or not self.root.is_dir():
            return None
        cand = self.root / subdir
        if cand.is_dir() and (cand / "manifest.json").is_file():
            return cand
        return None

    def get_extractor(self, config_name: str) -> LineExtractor | None:
        if config_name in ("baseline_regex", "baseline_a", "config_b", "config_c"):
            return self._regex
        if config_name in self._extractors:
            return self._extractors[config_name]
        subdir = BUNDLE_SUBDIRS.get(config_name)
        if subdir is None:
            return None
        bdir = self._bundle_path(subdir)
        if bdir is None:
            return None
        manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        if not _verify_bundle_checksums(bdir, manifest):
            raise RuntimeError(f"Checksum mismatch in model bundle {bdir.name}")
        if config_name == "ai_crf":
            ext: LineExtractor = CrfLineExtractor(bdir)
        elif config_name == "ai_bilstm_crf":
            ext = OnnxBiLstmCrfLineExtractor(bdir, apply_calibration=False)
        elif config_name == "ai_camembert":
            ext = OnnxTransformerMtlLineExtractor(bdir, apply_calibration=False)
        elif config_name == "ai_camembert_calibrated":
            ext = OnnxTransformerMtlLineExtractor(bdir, apply_calibration=True)
        else:
            return None
        self._extractors[config_name] = ext
        return ext

    def get_intent_classifier(self) -> LocalIntentClassifier | None:
        if self._intent_checked:
            return self._intent
        self._intent_checked = True
        bdir = self._bundle_path("intent_tfidf_v2")
        if bdir is not None:
            self._intent = LocalIntentClassifier(bdir)
        return self._intent

    def get_reranker(self) -> LocalBiEncoderReranker | None:
        if self._reranker_checked:
            return self._reranker
        self._reranker_checked = True
        bdir = self._bundle_path("reranker_biencoder_v2")
        if bdir is not None:
            self._reranker = LocalBiEncoderReranker(bdir)
        return self._reranker

    def list_models(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = [
            {
                "config_name": "baseline_regex",
                "model_name": "m0_regex",
                "model_family": "regex",
                "available": True,
                "loaded": True,
                "pretrained": False,
                "size_mb": 0.0,
                "artifact_sha256": None,
                "calibration_version": None,
            }
        ]
        for cfg_name, subdir in BUNDLE_SUBDIRS.items():
            bdir = self._bundle_path(subdir)
            if bdir is None:
                rows.append(
                    {
                        "config_name": cfg_name,
                        "model_name": cfg_name,
                        "model_family": "unavailable",
                        "available": False,
                        "loaded": False,
                        "pretrained": "camembert" in cfg_name,
                        "size_mb": None,
                        "artifact_sha256": None,
                        "calibration_version": None,
                    }
                )
                continue
            m = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
            cal_p = bdir / "calibration.json"
            cal = json.loads(cal_p.read_text(encoding="utf-8")) if cal_p.is_file() else None
            use_cal = cfg_name == "ai_camembert_calibrated"
            rows.append(
                {
                    "config_name": cfg_name,
                    "model_name": "m4_camembert_calibrated" if use_cal else m.get("model_name"),
                    "model_family": m.get("model_family"),
                    "available": True,
                    "loaded": cfg_name in self._extractors,
                    "pretrained": bool(m.get("pretrained", False)),
                    "size_mb": m.get("int8_size_mb") or m.get("artifact_size_mb"),
                    "artifact_sha256": (m.get("files") or {}).get("model_int8.onnx")
                    or (m.get("files") or {}).get("crf.crfsuite"),
                    "calibration_version": cal.get("calibration_version")
                    if (use_cal and cal)
                    else None,
                    "thresholds": cal.get("thresholds") if (use_cal and cal) else None,
                    "dev_strict_span_f1": m.get("best_dev_strict_span_f1"),
                    "trained_at_utc": m.get("trained_at_utc"),
                }
            )
        return rows
