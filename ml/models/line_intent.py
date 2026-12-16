"""Stage 1: Contextual Email Line Intent Classifier (ITEM / META / NOISE).

Compares `NaiveLineIntentClassifier` (v1.0 `split_raw_text` behavior — treats
every line as an RFQ item) against a contextual TF-IDF (word + char n-grams) +
structural feature + LogisticRegression classifier.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import yaml
from scipy.sparse import csr_matrix, hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix, f1_score

from ml.schema import LINE_INTENTS, SCHEMA_VERSION, EmailExample, read_jsonl

REPO_ROOT = Path(__file__).resolve().parents[2]
_BULLET_RE = re.compile(r"^(?:[-•*—]+|\d+[.)])\s+")


def _structural_features(lines: list[str]) -> np.ndarray:
    n = max(len(lines), 1)
    rows: list[list[float]] = []
    for i, line in enumerate(lines):
        s = line.strip()
        length = max(len(s), 1)
        digits = sum(ch.isdigit() for ch in s)
        upper = sum(ch.isupper() for ch in s)
        rows.append(
            [
                i / max(n - 1, 1),
                min(length / 120.0, 2.0),
                digits / length,
                upper / length,
                1.0 if _BULLET_RE.match(s) else 0.0,
                1.0 if "@" in s else 0.0,
                1.0 if ":" in s else 0.0,
                1.0 if "€" in s or "eur" in s.lower() else 0.0,
                1.0 if i == 0 else 0.0,
                1.0 if i >= n - 2 else 0.0,
            ]
        )
    return np.asarray(rows, dtype=np.float32)


def _contextual_texts(lines: list[str]) -> list[str]:
    out: list[str] = []
    n = len(lines)
    for i, curr in enumerate(lines):
        prev = lines[i - 1][:60] if i > 0 else "<BOS>"
        nxt = lines[i + 1][:60] if i + 1 < n else "<EOS>"
        out.append(f"PREV {prev} || CURR {curr} || NEXT {nxt}")
    return out


class NaiveLineIntentClassifier:
    """v1.0 baseline: treats every non-empty line as `ITEM_LINE`."""

    name = "intent_naive"

    def predict_lines(self, lines: list[str]) -> tuple[list[str], list[float], float]:
        t0 = time.perf_counter()
        preds = ["ITEM_LINE"] * len(lines)
        confs = [1.0] * len(lines)
        return preds, confs, (time.perf_counter() - t0) * 1000.0


class TfidfLineIntentClassifier:
    """Contextual TF-IDF + structural features + LogisticRegression classifier."""

    def __init__(self, bundle_dir: Path, name: str = "intent_tfidf_lr") -> None:
        self.bundle_dir = bundle_dir
        self.name = name
        blob = joblib.load(bundle_dir / "intent_model.joblib")
        self.word_vec: TfidfVectorizer = blob["word_vec"]
        self.char_vec: TfidfVectorizer = blob["char_vec"]
        self.clf: LogisticRegression = blob["clf"]

    def predict_lines(self, lines: list[str]) -> tuple[list[str], list[float], float]:
        t0 = time.perf_counter()
        if not lines:
            return [], [], 0.0
        ctx = _contextual_texts(lines)
        x_w = self.word_vec.transform(ctx)
        x_c = self.char_vec.transform([ln.lower() for ln in lines])
        x_s = csr_matrix(_structural_features(lines))
        x = hstack([x_w, x_c, x_s]).tocsr()
        probs = self.clf.predict_proba(x)
        idx = probs.argmax(axis=1)
        preds = [str(self.clf.classes_[k]) for k in idx]
        confs = [round(float(probs[r, k]), 6) for r, k in enumerate(idx)]
        return preds, confs, (time.perf_counter() - t0) * 1000.0


def evaluate_intent_classifier(
    clf: NaiveLineIntentClassifier | TfidfLineIntentClassifier,
    emails: list[EmailExample],
) -> dict[str, Any]:
    y_true: list[str] = []
    y_pred: list[str] = []
    latencies: list[float] = []
    for em in emails:
        texts = [ln.text for ln in em.lines]
        preds, _confs, ms = clf.predict_lines(texts)
        y_true.extend(ln.intent for ln in em.lines)
        y_pred.extend(preds)
        latencies.append(ms)

    labels = list(LINE_INTENTS)
    rep = classification_report(y_true, y_pred, labels=labels, output_dict=True, zero_division=0)
    cm = confusion_matrix(y_true, y_pred, labels=labels).tolist()
    sorted_lat = sorted(latencies)
    p95 = sorted_lat[int(0.95 * (len(sorted_lat) - 1))] if sorted_lat else 0.0
    return {
        "model": clf.name,
        "emails": len(emails),
        "total_lines": len(y_true),
        "macro_f1": round(
            float(f1_score(y_true, y_pred, labels=labels, average="macro", zero_division=0)), 4
        ),
        "item_line_precision": round(float(rep["ITEM_LINE"]["precision"]), 4),
        "item_line_recall": round(float(rep["ITEM_LINE"]["recall"]), 4),
        "item_line_f1": round(float(rep["ITEM_LINE"]["f1-score"]), 4),
        "per_class": {
            lbl: {
                "precision": round(float(rep[lbl]["precision"]), 4),
                "recall": round(float(rep[lbl]["recall"]), 4),
                "f1": round(float(rep[lbl]["f1-score"]), 4),
                "support": int(rep[lbl]["support"]),
            }
            for lbl in labels
        },
        "confusion_matrix": {"labels": labels, "matrix": cm},
        "latency_ms_p95_per_email": round(float(p95), 3),
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def train_tfidf_intent(config_path: Path) -> dict[str, Any]:
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    train_path = REPO_ROOT / cfg["train_path"]
    dev_path = REPO_ROOT / cfg["dev_path"]
    out_dir = REPO_ROOT / cfg["output_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)

    train_emails = [EmailExample.from_dict(r) for r in read_jsonl(train_path)]
    dev_emails = [EmailExample.from_dict(r) for r in read_jsonl(dev_path)]

    ctx_all: list[str] = []
    raw_all: list[str] = []
    struct_blocks: list[np.ndarray] = []
    y_all: list[str] = []
    for em in train_emails:
        texts = [ln.text for ln in em.lines]
        ctx_all.extend(_contextual_texts(texts))
        raw_all.extend(t.lower() for t in texts)
        struct_blocks.append(_structural_features(texts))
        y_all.extend(ln.intent for ln in em.lines)

    t0 = time.perf_counter()
    word_vec = TfidfVectorizer(
        ngram_range=tuple(cfg.get("word_ngram_range", [1, 2])),
        max_features=int(cfg.get("max_features_word", 15000)),
        sublinear_tf=True,
    )
    char_vec = TfidfVectorizer(
        analyzer="char_wb",
        ngram_range=tuple(cfg.get("char_ngram_range", [3, 5])),
        max_features=int(cfg.get("max_features_char", 25000)),
        sublinear_tf=True,
    )
    x_w = word_vec.fit_transform(ctx_all)
    x_c = char_vec.fit_transform(raw_all)
    x_s = csr_matrix(np.vstack(struct_blocks))
    x = hstack([x_w, x_c, x_s]).tocsr()

    clf = LogisticRegression(
        C=float(cfg.get("c", 2.0)),
        max_iter=1000,
        class_weight="balanced",
    )
    clf.fit(x, y_all)

    model_file = out_dir / "intent_model.joblib"
    joblib.dump({"word_vec": word_vec, "char_vec": char_vec, "clf": clf}, model_file)

    loaded = TfidfLineIntentClassifier(out_dir)
    dev_metrics = evaluate_intent_classifier(loaded, dev_emails)
    naive_metrics = evaluate_intent_classifier(NaiveLineIntentClassifier(), dev_emails)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "model_name": cfg.get("model_name", "intent_tfidf_lr"),
        "model_family": "tfidf_lr",
        "trained_at_utc": datetime.now(UTC).isoformat(),
        "train_emails": len(train_emails),
        "train_lines": len(y_all),
        "train_seconds": round(time.perf_counter() - t0, 2),
        "files": {model_file.name: _sha256(model_file)},
        "dev_metrics": dev_metrics,
        "dev_naive_baseline": naive_metrics,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Train Stage 1 TF-IDF line intent classifier.")
    parser.add_argument("--config", type=Path, default=REPO_ROOT / "ml/configs/line_intent.yaml")
    args = parser.parse_args()
    print(json.dumps(train_tfidf_intent(args.config.resolve()), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
