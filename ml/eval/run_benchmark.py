"""Unified CLI benchmark runner across M0–M4 and Stage 1 email intent classifiers.

Usage:
    python -m ml.eval.run_benchmark \
      --run-id phase2-baselines \
      --models m0_regex m1_crf \
      --splits dev_synth legacy_v1_dev legacy_v1_challenge \
      --publish
"""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ml.eval.metrics import CatalogV1Oracle, evaluate_predictions, paired_bootstrap_delta
from ml.eval.plots import generate_split_plots
from ml.eval.render_report import (
    publish_safe_report,
    render_html,
    render_markdown,
    write_errors_csv,
)
from ml.models.base import ExtractionPredictor, PredictionRecord
from ml.models.line_intent import (
    NaiveLineIntentClassifier,
    TfidfLineIntentClassifier,
    evaluate_intent_classifier,
)
from ml.models.m0_regex import RegexBaselinePredictor
from ml.models.m1_crf import CrfPredictor
from ml.schema import EmailExample, RfqExample, read_jsonl, write_jsonl

REPO_ROOT = Path(__file__).resolve().parents[2]

SPLIT_PATHS: dict[str, Path] = {
    "dev_synth": REPO_ROOT / "ml/data/datasets/generated/dev_synth.jsonl",
    "test_synth_ood": REPO_ROOT / "ml/data/datasets/generated/test_synth_ood.jsonl",
    "legacy_v1_dev": REPO_ROOT / "ml/data/datasets/legacy_v1/legacy_v1_dev.jsonl",
    "legacy_v1_challenge": REPO_ROOT / "ml/data/datasets/legacy_v1/legacy_v1_challenge.jsonl",
    "legacy_v1_test": REPO_ROOT / "ml/data/datasets/legacy_v1/legacy_v1_test.jsonl",
    "gold_test_manual": REPO_ROOT / "ml/data/datasets/gold_test_manual/gold_lines.jsonl",
}

EMAIL_SPLIT_PATHS: dict[str, Path] = {
    "dev_synth": REPO_ROOT / "ml/data/datasets/generated/emails_dev_synth.jsonl",
    "test_synth_ood": REPO_ROOT / "ml/data/datasets/generated/emails_test_synth_ood.jsonl",
    "gold_test_manual": REPO_ROOT / "ml/data/datasets/gold_test_manual/gold_emails.jsonl",
}

DEFAULT_BUNDLES: dict[str, Path] = {
    "m1_crf": REPO_ROOT / "artifacts/models/m1_crf_v2",
    "m2_bilstm_crf": REPO_ROOT / "artifacts/models/m2_bilstm_crf_v2",
    "m3_camembert_mtl": REPO_ROOT / "artifacts/models/m3_camembert_mtl_v2",
    "m4_camembert_calibrated": REPO_ROOT / "artifacts/models/m3_camembert_mtl_v2",
    "intent_tfidf_lr": REPO_ROOT / "artifacts/models/intent_tfidf_v2",
}


def _git_info() -> dict[str, Any]:
    commit = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
    ).strip()
    dirty = bool(
        subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO_ROOT, text=True).strip()
    )
    return {"commit": commit, "dirty": dirty}


def load_predictor(model_name: str, bundle_override: Path | None = None) -> ExtractionPredictor:
    if model_name == "m0_regex":
        return RegexBaselinePredictor()
    if model_name == "m1_crf":
        return CrfPredictor(bundle_override or DEFAULT_BUNDLES["m1_crf"])
    if model_name == "m2_bilstm_crf":
        from ml.models.onnx_runtime import OnnxBiLstmCrfPredictor

        return OnnxBiLstmCrfPredictor(bundle_override or DEFAULT_BUNDLES["m2_bilstm_crf"])
    if model_name in ("m3_camembert_mtl", "m4_camembert_calibrated"):
        from ml.models.onnx_runtime import OnnxTransformerMtlPredictor

        bdir = bundle_override or DEFAULT_BUNDLES[model_name]
        return OnnxTransformerMtlPredictor(
            bdir,
            name=model_name,
            apply_calibration=(model_name == "m4_camembert_calibrated"),
        )
    raise ValueError(f"Unknown model name: {model_name!r}")


def run_benchmark(
    *,
    run_id: str,
    model_names: list[str],
    split_names: list[str],
    report_root: Path | None = None,
    publish: bool = False,
    include_intent: bool = True,
    bootstrap_n: int = 1000,
    bundle_overrides: dict[str, Path] | None = None,
) -> dict[str, Any]:
    git_state = _git_info()
    out_dir = (report_root or (REPO_ROOT / "evaluation/reports_v2")) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    assets_dir = out_dir / "assets"
    preds_dir = out_dir / "predictions"
    oracle = CatalogV1Oracle()
    overrides = bundle_overrides or {}

    predictors: dict[str, ExtractionPredictor] = {
        mn: load_predictor(mn, overrides.get(mn)) for mn in model_names
    }

    # Optional Stage 1 email intent evaluation
    intent_results: dict[str, list[dict[str, Any]]] = {}
    if include_intent and DEFAULT_BUNDLES["intent_tfidf_lr"].is_dir():
        tfidf_clf = TfidfLineIntentClassifier(DEFAULT_BUNDLES["intent_tfidf_lr"])
        naive_clf = NaiveLineIntentClassifier()
        for sp in split_names:
            ep = EMAIL_SPLIT_PATHS.get(sp)
            if ep and ep.is_file():
                emails = [EmailExample.from_dict(r) for r in read_jsonl(ep)]
                intent_results[sp] = [
                    evaluate_intent_classifier(naive_clf, emails),
                    evaluate_intent_classifier(tfidf_clf, emails),
                ]

    splits_out: dict[str, Any] = {}
    all_errors: list[dict[str, Any]] = []
    errors_by_split: dict[str, list[dict[str, Any]]] = {}

    for sp in split_names:
        sp_path = SPLIT_PATHS[sp]
        if not sp_path.is_file():
            raise FileNotFoundError(f"Split file not found: {sp_path}")
        gold_rows = [RfqExample.from_dict(r) for r in read_jsonl(sp_path)]

        models_summary: dict[str, Any] = {}
        internals: dict[str, tuple[list[tuple[int, int, int]], list[int]]] = {}
        sp_errors: list[dict[str, Any]] = []

        for mn in model_names:
            pred_obj = predictors[mn]
            # Warmup 3 lines so CPU caches / ONNX sessions are steady before timing.
            for w_row in gold_rows[:3]:
                pred_obj.predict_one(w_row.text)

            preds: list[PredictionRecord] = []
            for g in gold_rows:
                rec = pred_obj.predict_one(g.text)
                rec.id = g.id
                preds.append(rec)

            write_jsonl(preds_dir / f"{sp}__{mn}.jsonl", [p.to_dict() for p in preds])
            size_mb = getattr(pred_obj, "artifact_size_mb", None)
            res, errs = evaluate_predictions(
                gold_rows, preds, model_name=mn, oracle=oracle, artifact_size_mb=size_mb
            )
            internals[mn] = (
                res.pop("_internal_per_row_counts"),
                res.pop("_internal_per_row_exact"),
            )
            models_summary[mn] = res
            sp_errors.extend(errs)

        # Paired bootstrap vs m0_regex (if present)
        boot: dict[str, Any] = {}
        if "m0_regex" in internals and bootstrap_n > 0:
            ca, ea = internals["m0_regex"]
            for mn in model_names:
                if mn == "m0_regex":
                    continue
                cb, eb = internals[mn]
                boot[mn] = paired_bootstrap_delta(ca, cb, ea, eb, n_resamples=bootstrap_n)

        intent_for_plot = intent_results[sp][-1] if sp in intent_results else None
        plot_files = generate_split_plots(
            sp, models_summary, assets_dir, intent_metrics=intent_for_plot
        )

        splits_out[sp] = {
            "count": len(gold_rows),
            "models": models_summary,
            "bootstrap_vs_baseline": boot,
            "plots": plot_files,
        }
        errors_by_split[sp] = sp_errors
        all_errors.extend(sp_errors)

    summary = {
        "run_id": run_id,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "git": git_state,
        "models": model_names,
        "splits": splits_out,
        "email_intent": intent_results,
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out_dir / "extraction_report.md").write_text(render_markdown(summary), encoding="utf-8")
    (out_dir / "extraction_report.html").write_text(
        render_html(summary, assets_dir), encoding="utf-8"
    )
    write_errors_csv(out_dir / "errors.csv", all_errors)

    if publish:
        publish_safe_report(out_dir, REPO_ROOT / "reports/published", summary, errors_by_split)

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run DevisMatch AI v2.0 extraction benchmark.")
    parser.add_argument("--run-id", type=str, required=True)
    parser.add_argument("--models", nargs="+", default=["m0_regex", "m1_crf"])
    parser.add_argument(
        "--splits",
        nargs="+",
        default=["dev_synth", "legacy_v1_dev", "legacy_v1_challenge"],
    )
    parser.add_argument(
        "--allow-gold", action="store_true", help="Required to score gold_test_manual."
    )
    parser.add_argument(
        "--allow-test", action="store_true", help="Required to score sealed test splits."
    )
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--no-intent", action="store_true")
    parser.add_argument("--bootstrap-n", type=int, default=1000)
    args = parser.parse_args()

    if "gold_test_manual" in args.splits and not args.allow_gold:
        raise SystemExit("Refusing to evaluate gold_test_manual without --allow-gold.")
    if any(s in ("test_synth_ood", "legacy_v1_test") for s in args.splits) and not args.allow_test:
        raise SystemExit("Refusing to evaluate test_synth_ood/legacy_v1_test without --allow-test.")

    summary = run_benchmark(
        run_id=args.run_id,
        model_names=args.models,
        split_names=args.splits,
        publish=args.publish,
        include_intent=not args.no_intent,
        bootstrap_n=args.bootstrap_n,
    )
    compact = {
        sp: {
            mn: {
                "slot_macro_f1": m["slot_macro_f1"],
                "slot_micro_f1": m["slot_micro"]["f1"],
                "span_strict_f1": m["span_strict"]["micro_f1"],
                "line_exact": m["line_exact_match"],
                "wrong_drafts": m["downstream"]["wrong_drafts"],
                "p95_ms": m["efficiency"]["latency_ms_p95"],
            }
            for mn, m in sd["models"].items()
        }
        for sp, sd in summary["splits"].items()
    }
    print(json.dumps(compact, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
