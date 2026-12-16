"""Lightweight CPU ONNX Runtime predictors for `M2` (BiLSTM-CRF) and `M3/M4` (CamemBERT-MTL).

Zero `torch` or `transformers` imports — depends strictly on `onnxruntime`,
`tokenizers`, and `numpy`, so the exact same decoder logic works identically in
`ml/` evaluation and `backend/` Docker serving.
"""

from __future__ import annotations

import json
import math
import time
import unicodedata
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort

from ml.models.base import PredictionRecord
from ml.models.crf_layer import crf_viterbi_and_marginals_np
from ml.postprocess import assemble_slots_from_spans
from ml.schema import (
    GRADE_CLASSES,
    HEAD_CLASSES,
    ID2LABEL,
    UNIT_CLASSES,
    EntitySpan,
    TokenSpan,
    bioes_to_spans,
    unicode_pretokenize,
)


def _softmax(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    scaled = logits.astype(np.float64) / max(float(temperature), 1e-4)
    scaled = scaled - np.max(scaled)
    exp_v = np.exp(scaled)
    return exp_v / np.sum(exp_v)


def _dir_size_mb(path: Path) -> float:
    return round(sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) / (1024 * 1024), 3)


def _pick_onnx_file(bundle_dir: Path, prefer_int8: bool = True) -> Path:
    int8 = bundle_dir / "model_int8.onnx"
    fp32 = bundle_dir / "model.onnx"
    if prefer_int8 and int8.is_file():
        return int8
    if fp32.is_file():
        return fp32
    raise FileNotFoundError(f"No model.onnx or model_int8.onnx found in {bundle_dir}")


def _decode_word_outputs(
    text: str,
    tokens: list[TokenSpan],
    emissions: np.ndarray,
    hidden: np.ndarray,
    crf_params: dict[str, np.ndarray],
    span_heads: dict[str, np.ndarray],
    *,
    calibration: dict[str, Any] | None,
    apply_calibration: bool,
) -> tuple[list[EntitySpan], Any, Any]:
    """Run NumPy Viterbi + Forward-Backward + pooled span classification heads."""
    w_len = min(len(tokens), emissions.shape[0])
    em = emissions[:w_len]
    hid = hidden[:w_len]
    toks = tokens[:w_len]

    crf_temp = 1.0
    head_temps = {"HEAD": 1.0, "GRADE": 1.0, "UNIT": 1.0}
    thresholds: dict[str, float] | None = None
    if apply_calibration and calibration:
        crf_temp = float(calibration.get("crf_temperature", 1.0))
        for k in ("HEAD", "GRADE", "UNIT"):
            head_temps[k] = float(calibration.get("head_temperatures", {}).get(k, 1.0))
        thresholds = {k: float(v) for k, v in (calibration.get("thresholds") or {}).items()}

    tag_ids, marginals = crf_viterbi_and_marginals_np(
        em,
        crf_params["transitions"],
        crf_params["start_transitions"],
        crf_params["end_transitions"],
        temperature=crf_temp,
    )
    tags = [ID2LABEL[int(tid)] for tid in tag_ids]
    raw_spans = bioes_to_spans(toks, tags, text)

    start_to_idx = {tok.start: i for i, tok in enumerate(toks)}
    end_to_idx = {tok.end: i for i, tok in enumerate(toks)}

    head_meta = {
        "HEAD": ("head_w", "head_b", HEAD_CLASSES),
        "GRADE": ("grade_w", "grade_b", GRADE_CLASSES),
        "UNIT": ("unit_w", "unit_b", UNIT_CLASSES),
    }

    enriched: list[EntitySpan] = []
    for sp in raw_spans:
        i0 = start_to_idx[sp.start]
        i1 = end_to_idx[sp.end]
        probs = [max(float(marginals[k, tag_ids[k]]), 1e-6) for k in range(i0, i1 + 1)]
        span_conf = math.exp(sum(math.log(p) for p in probs) / len(probs))
        canon: Any = None
        if sp.label in head_meta:
            wk, bk, classes = head_meta[sp.label]
            pooled = hid[i0 : i1 + 1].mean(axis=0).astype(np.float32)
            logits = pooled @ span_heads[wk].T + span_heads[bk]
            p_vec = _softmax(logits, temperature=head_temps[sp.label])
            best_idx = int(np.argmax(p_vec))
            canon = classes[best_idx]
            span_conf = float(span_conf * float(p_vec[best_idx]))
        enriched.append(
            EntitySpan(
                label=sp.label,
                start=sp.start,
                end=sp.end,
                text=sp.text,
                canonical=canon,
                confidence=round(min(max(span_conf, 0.0), 1.0), 6),
            )
        )

    raw_assembled = assemble_slots_from_spans(enriched, thresholds=None)
    assembled = (
        assemble_slots_from_spans(enriched, thresholds=thresholds) if thresholds else raw_assembled
    )
    return enriched, assembled, raw_assembled


def _make_session(onnx_path: Path, intra_threads: int = 4) -> ort.InferenceSession:
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = intra_threads
    opts.inter_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(
        str(onnx_path), sess_options=opts, providers=["CPUExecutionProvider"]
    )


class OnnxBiLstmCrfPredictor:
    """CPU ONNX predictor for `M2` (`Char-CNN + BiLSTM-CRF` trained from scratch)."""

    def __init__(
        self,
        bundle_dir: Path,
        *,
        name: str = "m2_bilstm_crf",
        prefer_int8: bool = True,
        apply_calibration: bool = False,
        intra_threads: int = 4,
    ) -> None:
        self.bundle_dir = bundle_dir
        self.name = name
        self.apply_calibration = apply_calibration
        self.manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        vocab_raw = json.loads((bundle_dir / "vocab.json").read_text(encoding="utf-8"))
        self.word2id: dict[str, int] = vocab_raw["word2id"]
        self.char2id: dict[str, int] = vocab_raw["char2id"]
        self.max_word_len = int(vocab_raw["max_word_len"])
        self.max_seq_len = int(self.manifest.get("max_seq_len", 128))
        self.unk_w = self.word2id["<UNK>"]
        self.pad_c = self.char2id["<CPAD>"]
        self.unk_c = self.char2id["<CUNK>"]

        self.onnx_path = _pick_onnx_file(bundle_dir, prefer_int8=prefer_int8)
        self.session = _make_session(self.onnx_path, intra_threads=intra_threads)
        crf_npz = np.load(bundle_dir / "crf_params.npz")
        self.crf_params = {
            k: crf_npz[k] for k in ("transitions", "start_transitions", "end_transitions")
        }
        heads_npz = np.load(bundle_dir / "span_heads.npz")
        self.span_heads = {k: heads_npz[k] for k in heads_npz.files}
        cal_path = bundle_dir / "calibration.json"
        self.calibration = (
            json.loads(cal_path.read_text(encoding="utf-8")) if cal_path.is_file() else None
        )
        self.artifact_size_mb = round(self.onnx_path.stat().st_size / (1024 * 1024), 3)

    def _encode(self, tokens: list[TokenSpan]) -> tuple[np.ndarray, np.ndarray]:
        trimmed = tokens[: self.max_seq_len]
        w_ids = []
        c_ids = []
        for tok in trimmed:
            nfkd = unicodedata.normalize("NFKD", tok.text)
            nw = "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()
            w_ids.append(self.word2id.get(nw, self.unk_w))
            row = [self.char2id.get(ch, self.unk_c) for ch in tok.text[: self.max_word_len]]
            if len(row) < self.max_word_len:
                row.extend([self.pad_c] * (self.max_word_len - len(row)))
            c_ids.append(row)
        return np.asarray([w_ids], dtype=np.int64), np.asarray([c_ids], dtype=np.int64)

    def forward_raw(self, text: str) -> tuple[list[TokenSpan], np.ndarray, np.ndarray]:
        tokens = unicode_pretokenize(text)[: self.max_seq_len]
        if not tokens:
            return [], np.zeros((0, 45), dtype=np.float32), np.zeros((0, 1), dtype=np.float32)
        w_arr, c_arr = self._encode(tokens)
        emissions, hidden = self.session.run(None, {"word_ids": w_arr, "char_ids": c_arr})
        return tokens, emissions[0], hidden[0]

    def predict_one(self, text: str) -> PredictionRecord:
        t0 = time.perf_counter()
        tokens, emissions, hidden = self.forward_raw(text)
        if not tokens:
            return PredictionRecord(text=text, latency_ms=(time.perf_counter() - t0) * 1000.0)
        enriched, assembled, raw_assembled = _decode_word_outputs(
            text,
            tokens,
            emissions,
            hidden,
            self.crf_params,
            self.span_heads,
            calibration=self.calibration,
            apply_calibration=self.apply_calibration,
        )
        return PredictionRecord(
            text=text,
            spans=enriched,
            slots=assembled.slots,
            raw_slots=raw_assembled.slots,
            confidences=raw_assembled.confidences,
            abstained=assembled.abstained,
            has_stainless_ambig=assembled.has_stainless_ambig,
            has_conflict=assembled.has_conflict,
            has_unit_conflict=assembled.has_unit_conflict,
            has_ambiguous_box=assembled.has_ambiguous_box,
            has_negation=assembled.has_negation,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )


def align_first_subwords(
    word_ids: list[int | None], num_words: int, max_word_len: int
) -> tuple[list[int], int]:
    """Return `(first_subword_idx, active_word_count)` from HuggingFace `word_ids`."""
    limit = min(num_words, max_word_len)
    first_idx: dict[int, int] = {}
    for pos, wid in enumerate(word_ids):
        if wid is not None and 0 <= wid < limit and wid not in first_idx:
            first_idx[wid] = pos
    # Stop at the first truncated word (if max_subword_len clipped the sequence).
    active = 0
    while active < limit and active in first_idx:
        active += 1
    out = [first_idx[i] for i in range(active)]
    return out, active


class OnnxTransformerMtlPredictor:
    """CPU ONNX predictor for `M3` / `M4` (`CamemBERT-base` + CRF + Span Multi-Task)."""

    def __init__(
        self,
        bundle_dir: Path,
        *,
        name: str = "m3_camembert_mtl",
        prefer_int8: bool = True,
        apply_calibration: bool = False,
        intra_threads: int = 4,
    ) -> None:
        from tokenizers import Tokenizer

        self.bundle_dir = bundle_dir
        self.name = name
        self.apply_calibration = apply_calibration
        self.manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        self.max_subword_len = int(self.manifest.get("max_subword_len", 160))
        self.max_word_len = int(self.manifest.get("max_word_len", 128))
        self.tokenizer = Tokenizer.from_file(str(bundle_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=self.max_subword_len)
        self.tokenizer.no_padding()

        self.onnx_path = _pick_onnx_file(bundle_dir, prefer_int8=prefer_int8)
        self.session = _make_session(self.onnx_path, intra_threads=intra_threads)
        crf_npz = np.load(bundle_dir / "crf_params.npz")
        self.crf_params = {
            k: crf_npz[k] for k in ("transitions", "start_transitions", "end_transitions")
        }
        heads_npz = np.load(bundle_dir / "span_heads.npz")
        self.span_heads = {k: heads_npz[k] for k in heads_npz.files}
        cal_path = bundle_dir / "calibration.json"
        self.calibration = (
            json.loads(cal_path.read_text(encoding="utf-8")) if cal_path.is_file() else None
        )
        self.artifact_size_mb = round(self.onnx_path.stat().st_size / (1024 * 1024), 3)

    def forward_raw(self, text: str) -> tuple[list[TokenSpan], np.ndarray, np.ndarray]:
        tokens = unicode_pretokenize(text)[: self.max_word_len]
        if not tokens:
            return [], np.zeros((0, 45), dtype=np.float32), np.zeros((0, 1), dtype=np.float32)
        enc = self.tokenizer.encode([t.text for t in tokens], is_pretokenized=True)
        first_idx, active = align_first_subwords(enc.word_ids, len(tokens), self.max_word_len)
        if active == 0:
            return [], np.zeros((0, 45), dtype=np.float32), np.zeros((0, 1), dtype=np.float32)

        input_ids = np.asarray([enc.ids], dtype=np.int64)
        attn_mask = np.asarray([enc.attention_mask], dtype=np.int64)
        fsw = np.asarray([first_idx], dtype=np.int64)
        emissions, hidden = self.session.run(
            None,
            {
                "input_ids": input_ids,
                "attention_mask": attn_mask,
                "first_subword_idx": fsw,
            },
        )
        return tokens[:active], emissions[0], hidden[0]

    def predict_one(self, text: str) -> PredictionRecord:
        t0 = time.perf_counter()
        tokens, emissions, hidden = self.forward_raw(text)
        if not tokens:
            return PredictionRecord(text=text, latency_ms=(time.perf_counter() - t0) * 1000.0)
        enriched, assembled, raw_assembled = _decode_word_outputs(
            text,
            tokens,
            emissions,
            hidden,
            self.crf_params,
            self.span_heads,
            calibration=self.calibration,
            apply_calibration=self.apply_calibration,
        )
        return PredictionRecord(
            text=text,
            spans=enriched,
            slots=assembled.slots,
            raw_slots=raw_assembled.slots,
            confidences=raw_assembled.confidences,
            abstained=assembled.abstained,
            has_stainless_ambig=assembled.has_stainless_ambig,
            has_conflict=assembled.has_conflict,
            has_unit_conflict=assembled.has_unit_conflict,
            has_ambiguous_box=assembled.has_ambiguous_box,
            has_negation=assembled.has_negation,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )
