"""Generate publication-grade PNG charts for DevisMatch AI v2.0 extraction reports."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import seaborn as sns

from ml.schema import CANONICAL_SLOTS

sns.set_theme(style="whitegrid", font_scale=0.95)

PALETTE = [
    "#64748b",  # M0 regex (slate)
    "#0ea5e9",  # M1 crf (sky)
    "#f59e0b",  # M2 bilstm-crf (amber)
    "#6366f1",  # M3 camembert (indigo)
    "#10b981",  # M4 calibrated (emerald)
]

MODEL_LABELS = {
    "m0_regex": "M0 Regex (v1.0)",
    "m1_crf": "M1 CRF",
    "m2_bilstm_crf": "M2 BiLSTM-CRF (scratch)",
    "m3_camembert_mtl": "M3 CamemBERT-MTL",
    "m4_camembert_calibrated": "M4 CamemBERT Calibrated",
}


def _label(name: str) -> str:
    return MODEL_LABELS.get(name, name)


def _color(name: str, idx: int) -> str:
    order = list(MODEL_LABELS.keys())
    if name in order:
        return PALETTE[order.index(name)]
    return PALETTE[idx % len(PALETTE)]


def generate_split_plots(
    split_name: str,
    models_summary: dict[str, dict[str, Any]],
    out_dir: Path,
    *,
    intent_metrics: dict[str, Any] | None = None,
) -> list[str]:
    """Write 6 PNG plots for `split_name` into `out_dir`; return generated filenames."""
    out_dir.mkdir(parents=True, exist_ok=True)
    generated: list[str] = []
    model_names = list(models_summary.keys())
    if not model_names:
        return generated

    # 1. Grouped bar chart: Slot Micro-F1 across noise slices.
    slices = sorted({sl for m in models_summary.values() for sl in m.get("slices", {})})
    if slices:
        fig, ax = plt.subplots(figsize=(max(9, len(slices) * 1.35), 4.8))
        x = np.arange(len(slices))
        w = 0.78 / len(model_names)
        for idx, mn in enumerate(model_names):
            vals = [
                models_summary[mn]["slices"].get(sl, {}).get("slot_micro_f1", 0.0) for sl in slices
            ]
            offset = (idx - (len(model_names) - 1) / 2) * w
            bars = ax.bar(x + offset, vals, width=w, label=_label(mn), color=_color(mn, idx))
            for bar, v in zip(bars, vals, strict=True):
                ax.text(
                    bar.get_x() + bar.get_width() / 2,
                    v + 0.012,
                    f"{v:.2f}",
                    ha="center",
                    va="bottom",
                    fontsize=7.5,
                    rotation=90 if len(model_names) >= 4 else 0,
                )
        ax.set_xticks(x)
        ax.set_xticklabels([s.replace("_", "\n") for s in slices])
        ax.set_ylim(0, 1.15)
        ax.set_ylabel("Canonical Slot Micro-F1")
        ax.set_title(f"Extraction Robustness Across Difficulty Slices — {split_name}")
        ax.legend(loc="lower center", bbox_to_anchor=(0.5, -0.28), ncol=min(3, len(model_names)))
        fig.tight_layout()
        fname = f"{split_name}_slice_f1.png"
        fig.savefig(out_dir / fname, dpi=160, bbox_inches="tight")
        plt.close(fig)
        generated.append(fname)

    # 2. Per-field F1 heatmap.
    mat = np.zeros((len(CANONICAL_SLOTS), len(model_names)))
    for j, mn in enumerate(model_names):
        for i, sl in enumerate(CANONICAL_SLOTS):
            mat[i, j] = models_summary[mn]["per_slot"][sl]["f1"]
    fig, ax = plt.subplots(figsize=(max(6.5, len(model_names) * 1.9), 5.0))
    sns.heatmap(
        mat,
        annot=True,
        fmt=".3f",
        cmap="YlGnBu",
        vmin=0.0,
        vmax=1.0,
        xticklabels=[_label(m) for m in model_names],
        yticklabels=list(CANONICAL_SLOTS),
        ax=ax,
    )
    ax.set_title(f"Per-Field Canonical Slot F1 — {split_name}")
    plt.xticks(rotation=18, ha="right")
    fig.tight_layout()
    fname = f"{split_name}_per_field_heatmap.png"
    fig.savefig(out_dir / fname, dpi=160, bbox_inches="tight")
    plt.close(fig)
    generated.append(fname)

    # 3. Confusion matrices for best model (plus optional line intent).
    best_model = max(model_names, key=lambda m: models_summary[m]["slot_macro_f1"])
    cm_dict = models_summary[best_model]["confusion_matrices"]
    panels = [("head", cm_dict["head"]), ("grade", cm_dict["grade"]), ("unit", cm_dict["unit"])]
    if intent_metrics and "confusion_matrix" in intent_metrics:
        panels.append(("line_intent", intent_metrics["confusion_matrix"]))
    fig, axes = plt.subplots(1, len(panels), figsize=(4.0 * len(panels), 3.6))
    if len(panels) == 1:
        axes = [axes]
    for ax, (title, blob) in zip(axes, panels, strict=True):
        arr = np.asarray(blob["matrix"], dtype=int)
        sns.heatmap(
            arr,
            annot=True,
            fmt="d",
            cmap="Blues",
            cbar=False,
            xticklabels=blob["labels"],
            yticklabels=blob["labels"],
            ax=ax,
        )
        ax.set_title(title)
        ax.set_xlabel("Predicted")
        ax.set_ylabel("Gold")
    fig.suptitle(f"Confusion Matrices ({_label(best_model)}) — {split_name}", y=1.02)
    fig.tight_layout()
    fname = f"{split_name}_confusion_matrices.png"
    fig.savefig(out_dir / fname, dpi=160, bbox_inches="tight")
    plt.close(fig)
    generated.append(fname)

    # 4. Calibration reliability diagram (probabilistic models only, excluding m0_regex).
    prob_models = [
        m
        for m in model_names
        if m != "m0_regex" and models_summary[m]["calibration"]["n_scored_predictions"] > 0
    ]
    if prob_models:
        fig, ax = plt.subplots(figsize=(5.6, 4.6))
        ax.plot([0, 1], [0, 1], "--", color="#94a3b8", label="Perfect calibration")
        for idx, mn in enumerate(prob_models):
            cal = models_summary[mn]["calibration"]
            xs = [
                b["avg_conf"] for b in cal["bins"] if b["count"] > 0 and b["avg_conf"] is not None
            ]
            ys = [
                b["accuracy"] for b in cal["bins"] if b["count"] > 0 and b["accuracy"] is not None
            ]
            if xs:
                ax.plot(
                    xs,
                    ys,
                    marker="o",
                    linewidth=2,
                    color=_color(mn, idx),
                    label=f"{_label(mn)} (ECE={cal['ece']:.4f})",
                )
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1.02)
        ax.set_xlabel("Mean Predicted Confidence")
        ax.set_ylabel("Empirical Slot Accuracy")
        ax.set_title(f"Calibration Reliability Diagram — {split_name}")
        ax.legend(loc="lower right", fontsize=8.5)
        fig.tight_layout()
        fname = f"{split_name}_reliability.png"
        fig.savefig(out_dir / fname, dpi=160, bbox_inches="tight")
        plt.close(fig)
        generated.append(fname)

        # 5. Risk-Coverage curve.
        fig, ax = plt.subplots(figsize=(5.8, 4.4))
        for idx, mn in enumerate(prob_models):
            rc = models_summary[mn]["calibration"]["risk_coverage"]
            if rc:
                covs = [pt["coverage"] for pt in rc]
                risks = [pt["error_rate"] * 100.0 for pt in rc]
                ax.plot(
                    covs, risks, marker=".", linewidth=2, color=_color(mn, idx), label=_label(mn)
                )
        ax.set_xlabel("Coverage (Fraction of Predicted Slots Auto-Filled)")
        ax.set_ylabel("Slot Error Rate on Kept Predictions (%)")
        ax.set_title(f"Selective Prediction Risk–Coverage Curve — {split_name}")
        ax.set_xlim(0, 1.02)
        ax.set_ylim(bottom=0)
        ax.legend(loc="upper left", fontsize=8.5)
        fig.tight_layout()
        fname = f"{split_name}_risk_coverage.png"
        fig.savefig(out_dir / fname, dpi=160, bbox_inches="tight")
        plt.close(fig)
        generated.append(fname)

    # 6. Latency vs Accuracy Pareto plot (with archived v1.0 external LLM reference).
    fig, ax = plt.subplots(figsize=(6.4, 4.4))
    for idx, mn in enumerate(model_names):
        ms = max(models_summary[mn]["efficiency"]["latency_ms_p95"], 0.1)
        f1 = models_summary[mn]["slot_macro_f1"]
        ax.scatter([ms], [f1], s=140, color=_color(mn, idx), zorder=4, label=_label(mn))
        ax.annotate(
            f"{_label(mn)}\n({ms:.1f} ms, {f1:.3f})",
            xy=(ms, f1),
            xytext=(8, -4 if idx % 2 == 0 else 8),
            textcoords="offset points",
            fontsize=8,
        )
    # Archived v1.0 Gemini reference point (latency measured in docs/ai-decision.md: 3179.6 ms p95).
    ax.axvline(
        3179.6,
        color="#ef4444",
        linestyle=":",
        linewidth=1.6,
        label="v1.0 Gemini API p95 (3,179.6 ms)",
    )
    ax.set_xscale("log")
    ax.set_xlim(0.2, 6500)
    ax.set_ylim(0.0, 1.08)
    ax.set_xlabel("CPU Inference Latency p95 (ms / line, log scale)")
    ax.set_ylabel("Canonical Slot Macro-F1")
    ax.set_title(f"Latency vs. Extraction Accuracy Pareto — {split_name}")
    ax.legend(loc="lower left", fontsize=7.8)
    fig.tight_layout()
    fname = f"{split_name}_latency_pareto.png"
    fig.savefig(out_dir / fname, dpi=160, bbox_inches="tight")
    plt.close(fig)
    generated.append(fname)

    return generated
