"""Render Markdown, self-contained HTML, CSV error logs, and sanitized UI publish bundles."""

from __future__ import annotations

import base64
import csv
import html
import json
import shutil
from pathlib import Path
from typing import Any

from ml.eval.plots import _label
from ml.schema import CANONICAL_SLOTS

# Sealed holdout splits whose raw error text must NEVER be copied into `reports/published/`.
SEALED_SPLITS = frozenset({"gold_test_manual", "legacy_v1_test"})


def write_errors_csv(path: Path, errors: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "id",
        "model",
        "error_type",
        "slices",
        "gold_route",
        "pred_route",
        "abstained_count",
        "text",
        "diff",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=cols)
        writer.writeheader()
        for row in errors:
            out = dict(row)
            out["diff"] = json.dumps(row["diff"], ensure_ascii=False)
            writer.writerow(out)


def render_markdown(summary: dict[str, Any]) -> str:
    lines: list[str] = [
        f"# DevisMatch AI v2.0 — Extraction Evaluation Report (`{summary['run_id']}`)",
        "",
        f"- **Generated (UTC):** `{summary['generated_at_utc']}`",
        f"- **Git commit:** `{summary['git']['commit']}` (dirty: `{summary['git']['dirty']}`)",
        "- **External LLM API calls:** `0` (`$0.00`)",
        f"- **Splits evaluated:** {', '.join(f'`{s}`' for s in summary['splits'])}",
        "",
    ]

    for split_name, sdata in summary["splits"].items():
        lines.extend(["---", "", f"## Split: `{split_name}` (`n = {sdata['count']}`)", ""])
        lines.append(
            "| Model | Strict Span F1 | Relaxed F1 | Slot Macro-F1 | Slot Micro-F1 | "
            "Line Exact | Null Halluc. | Inox Halluc. | Neg. Safety | Wrong Drafts | "
            "Draft Recall | ECE | p95 (ms) | Size (MB) |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for mn, m in sdata["models"].items():
            ece_s = f"{m['calibration']['ece']:.4f}" if m["calibration"]["ece"] is not None else "—"
            sz_s = f"{m['artifact_size_mb']:.1f}" if m["artifact_size_mb"] is not None else "—"
            lines.append(
                f"| **{_label(mn)}** | {m['span_strict']['micro_f1']:.4f} | "
                f"{m['span_relaxed_iou05']['f1']:.4f} | {m['slot_macro_f1']:.4f} | "
                f"{m['slot_micro']['f1']:.4f} | {m['line_exact_match']:.4f} | "
                f"{m['safety']['null_field_hallucination_rate']:.2%} | "
                f"{m['safety']['inox_ambig_hallucination_rate']:.2%} | "
                f"{m['safety']['negation_safety_rate']:.2%} | "
                f"**{m['downstream']['wrong_drafts']}** | "
                f"{m['downstream']['draft_recall']:.2%} | {ece_s} | "
                f"{m['efficiency']['latency_ms_p95']:.2f} | {sz_s} |"
            )
        lines.append("")

        # Paired bootstrap comparisons
        boot = sdata.get("bootstrap_vs_baseline", {})
        if boot:
            lines.extend(["### Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1000`)", ""])
            lines.append("| Model | Slot Micro-F1 Delta | 95% CI | Line Exact Delta | 95% CI |")
            lines.append("|---|---:|---|---:|---|")
            for mn, bd in boot.items():
                lines.append(
                    f"| {_label(mn)} | {bd['slot_micro_f1_delta']:+.4f} | "
                    f"`[{bd['slot_micro_f1_ci95'][0]:+.4f}, {bd['slot_micro_f1_ci95'][1]:+.4f}]` | "
                    f"{bd['line_exact_delta']:+.4f} | "
                    f"`[{bd['line_exact_ci95'][0]:+.4f}, {bd['line_exact_ci95'][1]:+.4f}]` |"
                )
            lines.append("")

        # Per-field F1 table
        model_names = list(sdata["models"].keys())
        lines.extend(["### Per-Field Canonical Slot F1", ""])
        lines.append("| Slot | " + " | ".join(_label(m) for m in model_names) + " |")
        lines.append("|---|" + "|".join("---:" for _ in model_names) + "|")
        for slot in CANONICAL_SLOTS:
            vals = [f"{sdata['models'][m]['per_slot'][slot]['f1']:.4f}" for m in model_names]
            lines.append(f"| `{slot}` | " + " | ".join(vals) + " |")
        lines.append("")

        # Per-slice breakdown
        all_slices = sorted({sl for m in sdata["models"].values() for sl in m["slices"]})
        if all_slices:
            lines.extend(["### Slice Breakdown (Canonical Slot Micro-F1)", ""])
            lines.append("| Slice | Count | " + " | ".join(_label(m) for m in model_names) + " |")
            lines.append("|---|---:|" + "|".join("---:" for _ in model_names) + "|")
            for sl in all_slices:
                cnt = next(
                    (
                        sdata["models"][m]["slices"][sl]["count"]
                        for m in model_names
                        if sl in sdata["models"][m]["slices"]
                    ),
                    0,
                )
                vals = [
                    f"{sdata['models'][m]['slices'].get(sl, {}).get('slot_micro_f1', 0.0):.4f}"
                    for m in model_names
                ]
                lines.append(f"| `{sl}` | {cnt} | " + " | ".join(vals) + " |")
            lines.append("")

        # Plots
        for fname in sdata.get("plots", []):
            lines.append(f"![{fname}](assets/{fname})")
            lines.append("")

    # Stage 1 email intent summary if present
    intent = summary.get("email_intent")
    if intent:
        lines.extend(["---", "", "## Stage 1: Email Line Intent Classification", ""])
        lines.append(
            "| Split | Model | Macro-F1 | ITEM Precision | ITEM Recall | ITEM F1 | p95 ms/email |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---:|")
        for sp_name, rows in intent.items():
            for r in rows:
                lines.append(
                    f"| `{sp_name}` | `{r['model']}` | {r['macro_f1']:.4f} | "
                    f"{r['item_line_precision']:.4f} | {r['item_line_recall']:.4f} | "
                    f"{r['item_line_f1']:.4f} | {r['latency_ms_p95_per_email']:.2f} |"
                )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _img_b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def render_html(summary: dict[str, Any], assets_dir: Path) -> str:
    """Render a standalone printable HTML report with embedded PNG charts."""
    parts: list[str] = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        f"<title>DevisMatch AI v2.0 Extraction Report — {html.escape(summary['run_id'])}</title>",
        "<style>"
        "body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:1180px;"
        "margin:24px auto;padding:0 20px;color:#0f172a;background:#f8fafc;}"
        "h1,h2,h3{color:#0f172a;} .meta{color:#475569;font-size:14px;margin-bottom:20px;}"
        ".card{background:#fff;border:1px solid #e2e8f0;border-radius:10px;"
        "padding:18px;margin:18px 0;"
        "box-shadow:0 1px 2px rgba(15,23,42,.04);}"
        "table{border-collapse:collapse;width:100%;font-size:13px;margin:10px 0;}"
        "th,td{border:1px solid #e2e8f0;padding:7px 9px;text-align:right;}"
        "th:first-child,td:first-child{text-align:left;}"
        "th{background:#f1f5f9;font-weight:600;}"
        ".plots{display:grid;grid-template-columns:repeat(auto-fit,minmax(460px,1fr));gap:14px;}"
        ".plots img{width:100%;border:1px solid #e2e8f0;border-radius:8px;background:#fff;}"
        ".badge-ok{color:#065f46;background:#d1fae5;padding:2px 7px;"
        "border-radius:999px;font-weight:600;}"
        ".badge-bad{color:#991b1b;background:#fee2e2;padding:2px 7px;"
        "border-radius:999px;font-weight:600;}"
        "</style></head><body>",
        "<h1>DevisMatch AI v2.0 — Extraction Report</h1>",
        f"<div class='meta'>Run <code>{html.escape(summary['run_id'])}</code> · "
        f"UTC <code>{html.escape(summary['generated_at_utc'])}</code> · "
        f"Commit <code>{html.escape(summary['git']['commit'])}</code> "
        f"(dirty={summary['git']['dirty']}) · External LLM API cost: <strong>$0.00</strong></div>",
    ]

    for split_name, sdata in summary["splits"].items():
        parts.append(
            f"<div class='card'><h2>Split: <code>{html.escape(split_name)}</code> "
            f"(n={sdata['count']})</h2>"
        )
        parts.append(
            "<table><thead><tr><th>Model</th><th>Strict Span F1</th><th>Relaxed F1</th>"
            "<th>Slot Macro-F1</th><th>Slot Micro-F1</th><th>Line Exact</th>"
            "<th>Null Halluc.</th><th>Inox Halluc.</th><th>Neg. Safety</th>"
            "<th>Wrong Drafts</th><th>Draft Recall</th><th>ECE</th>"
            "<th>p95 ms</th></tr></thead><tbody>"
        )
        for mn, m in sdata["models"].items():
            wd = m["downstream"]["wrong_drafts"]
            badge = (
                f"<span class='badge-ok'>{wd}</span>"
                if wd == 0
                else f"<span class='badge-bad'>{wd}</span>"
            )
            ece_s = f"{m['calibration']['ece']:.4f}" if m["calibration"]["ece"] is not None else "—"
            parts.append(
                f"<tr><td><strong>{html.escape(_label(mn))}</strong></td>"
                f"<td>{m['span_strict']['micro_f1']:.4f}</td>"
                f"<td>{m['span_relaxed_iou05']['f1']:.4f}</td>"
                f"<td>{m['slot_macro_f1']:.4f}</td>"
                f"<td>{m['slot_micro']['f1']:.4f}</td>"
                f"<td>{m['line_exact_match']:.4f}</td>"
                f"<td>{m['safety']['null_field_hallucination_rate']:.2%}</td>"
                f"<td>{m['safety']['inox_ambig_hallucination_rate']:.2%}</td>"
                f"<td>{m['safety']['negation_safety_rate']:.2%}</td>"
                f"<td>{badge}</td>"
                f"<td>{m['downstream']['draft_recall']:.2%}</td>"
                f"<td>{ece_s}</td>"
                f"<td>{m['efficiency']['latency_ms_p95']:.2f}</td></tr>"
            )
        parts.append("</tbody></table>")

        plots = sdata.get("plots", [])
        if plots:
            parts.append("<div class='plots'>")
            for fname in plots:
                fpath = assets_dir / fname
                if fpath.is_file():
                    parts.append(
                        f"<img src='data:image/png;base64,{_img_b64(fpath)}' "
                        f"alt='{html.escape(fname)}'>"
                    )
            parts.append("</div>")
        parts.append("</div>")

    parts.append("</body></html>")
    return "\n".join(parts)


def publish_safe_report(
    report_dir: Path,
    published_root: Path,
    summary: dict[str, Any],
    errors_by_split: dict[str, list[dict[str, Any]]],
) -> Path:
    """Copy aggregate summary, charts, and non-sealed sample errors to `reports/published/`."""
    run_id = summary["run_id"]
    dest = published_root / run_id
    dest.mkdir(parents=True, exist_ok=True)
    dest_assets = dest / "assets"
    src_assets = report_dir / "assets"
    if src_assets.is_dir():
        if dest_assets.exists():
            shutil.rmtree(dest_assets)
        shutil.copytree(src_assets, dest_assets)

    safe_samples: dict[str, list[dict[str, Any]]] = {}
    for split_name, rows in errors_by_split.items():
        if split_name in SEALED_SPLITS or split_name == "test_synth_ood":
            continue
        safe_samples[split_name] = rows[:40]

    pub_summary = dict(summary)
    pub_summary["sample_errors"] = safe_samples
    (dest / "summary.json").write_text(
        json.dumps(pub_summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    for fname in ("extraction_report.md", "extraction_report.html"):
        src = report_dir / fname
        if src.is_file():
            shutil.copy2(src, dest / fname)
    return dest
