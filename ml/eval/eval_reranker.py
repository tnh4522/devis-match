"""Evaluate Stage 3 Semantic Bi-Encoder Reranker vs RapidFuzz across splits and CH-001..003.

Usage:
    python -m ml.eval.eval_reranker \
      --bundle-dir artifacts/models/reranker_biencoder_v2 \
      --output reports/published/v2.0.0-final/reranker_eval.json
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ml.models.reranker import (
    OnnxBiEncoderReranker,
    build_hard_ranking_queries,
    evaluate_ranking,
    load_catalog_rows,
    rapidfuzz_scorer,
)
from ml.schema import RfqExample, read_jsonl

REPO_ROOT = Path(__file__).resolve().parents[2]

SPLIT_PATHS: dict[str, Path] = {
    "dev_synth": REPO_ROOT / "ml/data/datasets/generated/dev_synth.jsonl",
    "test_synth_ood": REPO_ROOT / "ml/data/datasets/generated/test_synth_ood.jsonl",
    "gold_test_manual": REPO_ROOT / "ml/data/datasets/gold_test_manual/gold_lines.jsonl",
}

CHALLENGE_PROBES: list[tuple[str, str, int, int, str, str]] = [
    ("CH-001", "250 vis tete cylindriqe 6 pans creux M6x20 inox A2.", 6, 20, "A2", "CHC-06-020-A2"),
    ("CH-002", "100 vis BTR M6x20 inox A4.", 6, 20, "A4", "CHC-06-020-A4"),
    (
        "CH-003",
        "Merci de chiffrer 150 pcs vis DIN 933 M8x30 inox A2.",
        8,
        30,
        "A2",
        "TH-08-030-A2",
    ),
]


def run_reranker_eval(
    bundle_dir: Path,
    *,
    splits: list[str],
    catalog_csv: Path,
    limit_per_split: int = 500,
) -> dict[str, Any]:
    catalog = load_catalog_rows(catalog_csv)
    reranker = OnnxBiEncoderReranker(bundle_dir, prefer_int8=True)

    split_metrics: dict[str, Any] = {}
    for sp in splits:
        rows = [RfqExample.from_dict(r) for r in read_jsonl(SPLIT_PATHS[sp])]
        queries = build_hard_ranking_queries(rows, catalog, limit=limit_per_split)
        split_metrics[sp] = {
            "queries": len(queries),
            "rapidfuzz": evaluate_ranking(queries, rapidfuzz_scorer, "rapidfuzz"),
            "biencoder_int8": evaluate_ranking(
                queries, reranker.score_candidates, "biencoder_int8"
            ),
        }

    probes_out: list[dict[str, Any]] = []
    for pid, text, t_mm, l_mm, grade, target_sku in CHALLENGE_PROBES:
        cands = [
            r
            for r in catalog
            if int(r["thread_mm"]) == t_mm and int(r["length_mm"]) == l_mm and r["grade"] == grade
        ]
        rf_scores = rapidfuzz_scorer(text, cands)
        bi_scores = reranker.score_candidates(text, cands)
        rf_ranked = [
            {"sku": cands[i]["sku"], "score": round(rf_scores[i], 3)}
            for i in sorted(range(len(cands)), key=lambda i: (-rf_scores[i], cands[i]["sku"]))
        ]
        bi_ranked = [
            {"sku": cands[i]["sku"], "score": round(bi_scores[i], 4)}
            for i in sorted(range(len(cands)), key=lambda i: (-bi_scores[i], cands[i]["sku"]))
        ]
        probes_out.append(
            {
                "id": pid,
                "target_sku": target_sku,
                "rapidfuzz_top1": rf_ranked[0]["sku"],
                "rapidfuzz_correct": rf_ranked[0]["sku"] == target_sku,
                "biencoder_top1": bi_ranked[0]["sku"],
                "biencoder_correct": bi_ranked[0]["sku"] == target_sku,
                "rapidfuzz_ranking": rf_ranked,
                "biencoder_ranking": bi_ranked,
            }
        )

    return {
        "evaluated_at_utc": datetime.now(UTC).isoformat(),
        "bundle": bundle_dir.name,
        "backbone": reranker.manifest.get("backbone"),
        "int8_size_mb": reranker.manifest.get("int8_size_mb"),
        "splits": split_metrics,
        "challenge_probes": probes_out,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Stage 3 semantic reranker vs RapidFuzz.")
    parser.add_argument(
        "--bundle-dir", type=Path, default=REPO_ROOT / "artifacts/models/reranker_biencoder_v2"
    )
    parser.add_argument(
        "--catalog", type=Path, default=REPO_ROOT / "data/catalog/catalog.csv"
    )
    parser.add_argument(
        "--splits", nargs="+", default=["dev_synth", "test_synth_ood", "gold_test_manual"]
    )
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    res = run_reranker_eval(
        args.bundle_dir.resolve(), splits=args.splits, catalog_csv=args.catalog.resolve()
    )
    text = json.dumps(res, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
