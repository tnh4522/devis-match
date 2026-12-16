"""M1 Classical ML Baseline: Linear-Chain CRF + char-ngram TF-IDF canonicalizer.

Uses strictly domain-agnostic lexical, orthographic, shape, and character
n-gram features over `unicode_pretokenize` tokens, paired with per-attribute
`TfidfVectorizer(char_wb) + LogisticRegression` heads for canonicalization.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import pycrfsuite
import yaml
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from ml.models.base import PredictionRecord
from ml.postprocess import assemble_slots_from_spans
from ml.schema import (
    SCHEMA_VERSION,
    EntitySpan,
    RfqExample,
    TokenSpan,
    bioes_to_spans,
    read_jsonl,
    spans_to_bioes,
    unicode_pretokenize,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _word_shape(text: str) -> str:
    chars: list[str] = []
    for ch in text[:16]:
        if ch.isdigit():
            chars.append("d")
        elif ch.isalpha():
            chars.append("X" if ch.isupper() else "x")
        else:
            chars.append(ch)
    return "".join(chars)


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def token_features(tokens: list[TokenSpan], i: int, raw_text_len: int) -> dict[str, Any]:
    tok = tokens[i]
    w = tok.text
    wl = w.lower()
    wa = _strip_accents(wl)
    feats: dict[str, Any] = {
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
        "pos.rel": round(i / max(len(tokens) - 1, 1), 1),
        "char.end": tok.end == raw_text_len,
    }
    if tok.kind == "D":
        feats["d.len"] = len(w)
    for offset in (-2, -1, 1, 2):
        j = i + offset
        tag = f"p{offset}"
        if 0 <= j < len(tokens):
            nt = tokens[j]
            nwa = _strip_accents(nt.text.lower())
            feats[f"{tag}.ascii"] = nwa
            feats[f"{tag}.kind"] = nt.kind
            feats[f"{tag}.shape"] = _word_shape(nt.text)
            if abs(offset) == 1:
                # Signal whether adjacent token had whitespace between them (e.g. M6 vs M 6).
                gap = nt.start - tok.end if offset == 1 else tok.start - nt.end
                feats[f"{tag}.glued"] = gap == 0
                feats[f"{tag}.bigram"] = f"{wa}_{nwa}" if offset == 1 else f"{nwa}_{wa}"
        else:
            feats[f"{tag}.BOS_EOS"] = "BOS" if j < 0 else "EOS"
    return feats


def sent_features(text: str) -> tuple[list[TokenSpan], list[dict[str, Any]]]:
    tokens = unicode_pretokenize(text)
    return tokens, [token_features(tokens, i, len(text)) for i in range(len(tokens))]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _dir_size_mb(path: Path) -> float:
    total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return round(total / (1024.0 * 1024.0), 3)


def train_m1_crf(config_path: Path) -> dict[str, Any]:
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    train_path = REPO_ROOT / cfg["train_path"]
    out_dir = REPO_ROOT / cfg["output_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = [RfqExample.from_dict(r) for r in read_jsonl(train_path)]
    t0 = time.perf_counter()

    trainer = pycrfsuite.Trainer(verbose=False)
    crf_cfg = cfg.get("crf", {})
    trainer.select(crf_cfg.get("algorithm", "lbfgs"))
    trainer.set_params(
        {
            "c1": float(crf_cfg.get("c1", 0.1)),
            "c2": float(crf_cfg.get("c2", 0.1)),
            "max_iterations": int(crf_cfg.get("max_iterations", 160)),
            "feature.possible_transitions": bool(crf_cfg.get("all_possible_transitions", True)),
        }
    )

    span_texts: dict[str, list[str]] = {"HEAD": [], "GRADE": [], "UNIT": []}
    span_labels: dict[str, list[str]] = {"HEAD": [], "GRADE": [], "UNIT": []}

    for ex in rows:
        tokens, feats = sent_features(ex.text)
        tags = spans_to_bioes(tokens, ex.spans)
        trainer.append(feats, tags)
        for sp in ex.spans:
            if sp.label in span_texts and sp.canonical is not None:
                span_texts[sp.label].append(_strip_accents(sp.text.lower()))
                span_labels[sp.label].append(str(sp.canonical))

    crf_file = out_dir / "crf.crfsuite"
    trainer.train(str(crf_file))

    can_cfg = cfg.get("canonicalizer", {})
    ngram = tuple(can_cfg.get("char_ngram_range", [2, 5]))
    c_val = float(can_cfg.get("c", 4.0))
    canonicalizers: dict[str, Pipeline] = {}
    for label in ("HEAD", "GRADE", "UNIT"):
        pipe = Pipeline(
            [
                (
                    "tfidf",
                    TfidfVectorizer(analyzer="char_wb", ngram_range=ngram, sublinear_tf=True),
                ),
                ("clf", LogisticRegression(max_iter=1000, C=c_val)),
            ]
        )
        pipe.fit(span_texts[label], span_labels[label])
        canonicalizers[label] = pipe

    can_file = out_dir / "canonicalizers.joblib"
    joblib.dump(canonicalizers, can_file)

    elapsed = round(time.perf_counter() - t0, 2)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "model_name": cfg.get("model_name", "m1_crf"),
        "model_family": "crf",
        "pretrained": False,
        "trained_at_utc": datetime.now(UTC).isoformat(),
        "train_examples": len(rows),
        "train_dataset_sha256": _sha256(train_path),
        "train_seconds": elapsed,
        "files": {
            crf_file.name: _sha256(crf_file),
            can_file.name: _sha256(can_file),
        },
        "artifact_size_mb": _dir_size_mb(out_dir),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


class CrfPredictor:
    """Loaded `M1` CRF + char-ngram canonicalizer predictor."""

    def __init__(
        self,
        bundle_dir: Path,
        *,
        thresholds: dict[str, float] | None = None,
        name: str = "m1_crf",
    ) -> None:
        self.bundle_dir = bundle_dir
        self.name = name
        self.thresholds = thresholds
        self.tagger = pycrfsuite.Tagger()
        self.tagger.open(str(bundle_dir / "crf.crfsuite"))
        self.canonicalizers: dict[str, Pipeline] = joblib.load(bundle_dir / "canonicalizers.joblib")
        self.manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        self.artifact_size_mb = _dir_size_mb(bundle_dir)

    def predict_one(self, text: str) -> PredictionRecord:
        t0 = time.perf_counter()
        tokens, feats = sent_features(text)
        if not tokens:
            return PredictionRecord(text=text, latency_ms=(time.perf_counter() - t0) * 1000.0)

        self.tagger.set(feats)
        tags = self.tagger.tag()
        marginals = [float(self.tagger.marginal(tag, i)) for i, tag in enumerate(tags)]
        raw_spans = bioes_to_spans(tokens, tags, text)

        start_to_idx = {tok.start: i for i, tok in enumerate(tokens)}
        end_to_idx = {tok.end: i for i, tok in enumerate(tokens)}

        enriched: list[EntitySpan] = []
        for sp in raw_spans:
            i0 = start_to_idx[sp.start]
            i1 = end_to_idx[sp.end]
            # Geometric mean of token marginals over the span.
            probs = [max(marginals[k], 1e-6) for k in range(i0, i1 + 1)]
            span_conf = math.exp(sum(math.log(p) for p in probs) / len(probs))
            canon: Any = None
            if sp.label in self.canonicalizers:
                pipe = self.canonicalizers[sp.label]
                norm_txt = _strip_accents(sp.text.lower())
                p_vec = pipe.predict_proba([norm_txt])[0]
                best_idx = int(p_vec.argmax())
                canon = str(pipe.classes_[best_idx])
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
        if self.thresholds:
            assembled = assemble_slots_from_spans(enriched, thresholds=self.thresholds)
        else:
            assembled = raw_assembled

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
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
            latency_ms=elapsed_ms,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Train M1 CRF baseline.")
    parser.add_argument("--config", type=Path, default=REPO_ROOT / "ml/configs/m1_crf.yaml")
    args = parser.parse_args()
    manifest = train_m1_crf(args.config.resolve())
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
