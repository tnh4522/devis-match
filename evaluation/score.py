"""Independent offline scorer for DevisMatch prediction JSONL files.

Compares predictions against `evaluation/ground_truth/expected_{split}.csv`
across all 5 graded fields (`route`, `sku`, `requested`, `proposed`,
`total_cents`) and runs a standalone arithmetic check against `catalog.csv`.

Usage:
    python evaluation/score.py --split dev \
        --predictions evaluation/runs/baseline-dev.jsonl \
        --report-prefix evaluation/reports/baseline-dev
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.catalog.normalize import parse_eur_to_cents  # noqa: E402
from app.matching.pricing import compute_box_pricing  # noqa: E402


@dataclass(frozen=True)
class ExpectedRow:
    rfq_id: str
    split: str
    route: str
    sku: str | None
    requested: int | None
    pack_qty: int | None
    boxes: int | None
    proposed: int | None
    total_cents: int | None
    reason_vi: str


def _opt_int(raw: str) -> int | None:
    cleaned = raw.strip()
    return int(cleaned) if cleaned else None


def _opt_str(raw: str) -> str | None:
    cleaned = raw.strip()
    return cleaned or None


def _opt_cents(raw: str) -> int | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    dec = Decimal(cleaned.replace(",", "."))
    cents = dec * Decimal(100)
    if cents != cents.to_integral_value():
        raise ValueError(f"Non-cent total_eur in ground truth: {raw!r}")
    return int(cents)


def load_expected(path: Path) -> dict[str, ExpectedRow]:
    rows: dict[str, ExpectedRow] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rfq_id = row["rfq_id"].strip()
            if rfq_id in rows:
                raise ValueError(f"Duplicate rfq_id in expected file: {rfq_id}")
            rows[rfq_id] = ExpectedRow(
                rfq_id=rfq_id,
                split=row["split"].strip(),
                route=row["route"].strip().upper(),
                sku=_opt_str(row["sku"]),
                requested=_opt_int(row["requested"]),
                pack_qty=_opt_int(row["pack_qty"]),
                boxes=_opt_int(row["boxes"]),
                proposed=_opt_int(row["proposed"]),
                total_cents=_opt_cents(row["total_eur"]),
                reason_vi=row["reason_vi"].strip(),
            )
    return rows


def load_predictions(path: Path) -> dict[str, dict[str, Any]]:
    preds: dict[str, dict[str, Any]] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line_no, raw in enumerate(handle, start=1):
            text = raw.strip()
            if not text:
                continue
            obj = json.loads(text)
            rfq_id = str(obj["rfq_id"]).strip()
            if rfq_id in preds:
                raise ValueError(f"Duplicate rfq_id {rfq_id!r} at {path.name}:{line_no}")
            preds[rfq_id] = obj
    return preds


def load_catalog_lookup(path: Path) -> dict[str, tuple[int, int]]:
    lookup: dict[str, tuple[int, int]] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            lookup[row["sku"].strip()] = (
                int(row["pack_qty"]),
                parse_eur_to_cents(row["price_eur_box"]),
            )
    return lookup


def score_predictions(
    *,
    expected: dict[str, ExpectedRow],
    predictions: dict[str, dict[str, Any]],
    catalog_lookup: dict[str, tuple[int, int]] | None = None,
) -> dict[str, Any]:
    expected_ids = set(expected.keys())
    pred_ids = set(predictions.keys())
    missing_ids = sorted(expected_ids - pred_ids)
    extra_ids = sorted(pred_ids - expected_ids)
    if missing_ids or extra_ids:
        raise ValueError(
            f"ID coverage mismatch: missing={missing_ids}, extra={extra_ids}"
        )

    total = len(expected)
    exact_matches = 0
    predicted_drafts = 0
    correct_drafts = 0
    wrong_drafts = 0
    eligible_drafts = 0
    priced_rows = 0
    top1_sku_matches = 0
    recall_at_5_matches = 0
    technical_errors = 0
    route_counts_expected: Counter[str] = Counter()
    route_counts_predicted: Counter[str] = Counter()

    errors: list[dict[str, Any]] = []
    excel_rows: list[dict[str, str]] = []

    for rfq_id in sorted(expected.keys()):
        exp = expected[rfq_id]
        pred = predictions[rfq_id]
        p_route = pred.get("route")
        p_sku = pred.get("sku") or None
        p_req = pred.get("requested")
        p_prop = pred.get("proposed")
        p_cents = pred.get("total_cents")
        p_err = pred.get("error")
        p_cands = list(pred.get("candidate_skus") or [])[:5]

        route_counts_expected[exp.route] += 1
        route_counts_predicted[str(p_route)] += 1

        if exp.route == "DRAFT":
            eligible_drafts += 1
        if exp.sku is not None:
            priced_rows += 1
            if p_err is None:
                if p_sku == exp.sku:
                    top1_sku_matches += 1
                if p_sku == exp.sku or exp.sku in p_cands:
                    recall_at_5_matches += 1

        if p_err is not None:
            technical_errors += 1

        mismatches: dict[str, dict[str, Any]] = {}
        for field, e_val, p_val in (
            ("route", exp.route, p_route),
            ("sku", exp.sku, p_sku),
            ("requested", exp.requested, p_req),
            ("proposed", exp.proposed, p_prop),
            ("total_cents", exp.total_cents, p_cents),
        ):
            if e_val != p_val:
                mismatches[field] = {"expected": e_val, "predicted": p_val}

        is_exact = (p_err is None) and not mismatches
        if is_exact:
            exact_matches += 1

        is_wrong_draft = False
        if p_route == "DRAFT":
            predicted_drafts += 1
            if is_exact:
                correct_drafts += 1
            else:
                wrong_drafts += 1
                is_wrong_draft = True

        if not is_exact:
            errors.append(
                {
                    "rfq_id": rfq_id,
                    "is_wrong_draft": is_wrong_draft,
                    "error": p_err,
                    "reason_code": pred.get("reason_code"),
                    "mismatches": mismatches,
                    "expected_reason_vi": exp.reason_vi,
                }
            )

        excel_rows.append(
            {
                "rfq_id": rfq_id,
                "route": "" if p_route is None else str(p_route),
                "sku": "" if p_sku is None else str(p_sku),
                "requested": "" if p_req is None else str(p_req),
                "proposed": "" if p_prop is None else str(p_prop),
                "total_eur": "" if p_cents is None else f"{Decimal(p_cents) / 100:.2f}",
            }
        )

    # Standalone arithmetic verification on all ground-truth priced rows.
    arith_checked = 0
    arith_passed = 0
    arith_failures: list[dict[str, Any]] = []
    if catalog_lookup is not None:
        for rfq_id in sorted(expected.keys()):
            exp = expected[rfq_id]
            if exp.sku is None or exp.requested is None:
                continue
            arith_checked += 1
            pack_qty, price_cents = catalog_lookup[exp.sku]
            res = compute_box_pricing(
                requested=exp.requested, pack_qty=pack_qty, price_cents_box=price_cents
            )
            ok = (
                res.pack_qty == exp.pack_qty
                and res.boxes == exp.boxes
                and res.proposed == exp.proposed
                and res.total_cents == exp.total_cents
                and res.route == exp.route
            )
            if ok:
                arith_passed += 1
            else:
                arith_failures.append(
                    {
                        "rfq_id": rfq_id,
                        "sku": exp.sku,
                        "requested": exp.requested,
                        "expected": {
                            "route": exp.route,
                            "pack_qty": exp.pack_qty,
                            "boxes": exp.boxes,
                            "proposed": exp.proposed,
                            "total_cents": exp.total_cents,
                        },
                        "actual": {
                            "route": res.route,
                            "pack_qty": res.pack_qty,
                            "boxes": res.boxes,
                            "proposed": res.proposed,
                            "total_cents": res.total_cents,
                        },
                    }
                )

    draft_precision = (correct_drafts / predicted_drafts) if predicted_drafts > 0 else None
    draft_recall = (correct_drafts / eligible_drafts) if eligible_drafts > 0 else None
    draft_rate = (predicted_drafts / total) if total > 0 else None
    exact_rate = (exact_matches / total) if total > 0 else None
    top1_rate = (top1_sku_matches / priced_rows) if priced_rows > 0 else None
    recall5_rate = (recall_at_5_matches / priced_rows) if priced_rows > 0 else None

    return {
        "total": total,
        "unique_ids": len(pred_ids),
        "technical_errors": technical_errors,
        "metrics": {
            "wrong_drafts": wrong_drafts,
            "predicted_drafts": predicted_drafts,
            "correct_drafts": correct_drafts,
            "eligible_drafts": eligible_drafts,
            "draft_precision": draft_precision,
            "draft_recall": draft_recall,
            "draft_rate": draft_rate,
            "exact_matches": exact_matches,
            "exact_match_rate": exact_rate,
            "priced_rows": priced_rows,
            "top1_sku_matches": top1_sku_matches,
            "top1_sku_rate": top1_rate,
            "recall_at_5_matches": recall_at_5_matches,
            "recall_at_5_rate": recall5_rate,
        },
        "arithmetic_check": {
            "checked": arith_checked,
            "passed": arith_passed,
            "failures": arith_failures,
        },
        "route_counts": {
            "expected": dict(sorted(route_counts_expected.items())),
            "predicted": dict(sorted(route_counts_predicted.items())),
        },
        "errors": errors,
        "excel_rows": excel_rows,
    }


def _fmt_ratio(num: int, den: int) -> str:
    if den == 0:
        return "chưa xác định"
    return f"{num}/{den} ({100.0 * num / den:.1f}%)"


def render_markdown(
    *,
    split: str,
    predictions_path: Path,
    meta: dict[str, Any] | None,
    result: dict[str, Any],
) -> str:
    m = result["metrics"]
    ar = result["arithmetic_check"]
    lines = [
        f"# Báo cáo chấm điểm độc lập · `{split}`",
        "",
        f"- **Thời điểm chấm (UTC):** `{datetime.now(UTC).isoformat()}`",
        f"- **Tệp dự đoán:** `{predictions_path.name}`",
    ]
    if meta:
        lines += [
            f"- **Cấu hình:** `{meta.get('config_name')}` (`{meta.get('config_version')}`)",
            f"- **Phiên bản danh mục:** `{meta.get('catalog_version')}`",
            f"- **Git commit:** `{meta.get('git', {}).get('commit')}` "
            f"(dirty: `{meta.get('git', {}).get('dirty')}`)",
            f"- **Chế độ gọi:** `{meta.get('transport_mode')}` · "
            f"AI thật: `{meta.get('real_ai_calls')}`",
            f"- **Độ trễ:** p50 = `{meta.get('latency_ms_p50')}` ms · "
            f"p95 = `{meta.get('latency_ms_p95')}` ms",
        ]
    draft_recall_str = _fmt_ratio(m["correct_drafts"], m["eligible_drafts"])
    lines += [
        "",
        "## Chỉ số tổng hợp",
        "",
        "| Chỉ số | Kết quả |",
        "|---|---|",
        f"| **Nháp sai (Wrong drafts)** | **`{m['wrong_drafts']}`** |",
        f"| Độ chính xác của nháp | {_fmt_ratio(m['correct_drafts'], m['predicted_drafts'])} |",
        f"| Khả năng xử lý dòng đủ điều kiện | {draft_recall_str} |",
        f"| Tỷ lệ lập nháp | {_fmt_ratio(m['predicted_drafts'], result['total'])} |",
        f"| Đúng cả dòng (5 trường) | {_fmt_ratio(m['exact_matches'], result['total'])} |",
        f"| Đúng SKU Top-1 | {_fmt_ratio(m['top1_sku_matches'], m['priced_rows'])} |",
        f"| Recall@5 | {_fmt_ratio(m['recall_at_5_matches'], m['priced_rows'])} |",
        f"| Lỗi kỹ thuật / HTTP | `{result['technical_errors']}` |",
        f"| Độ đúng số học (độc lập) | {_fmt_ratio(ar['passed'], ar['checked'])} |",
        "",
        "## Phân bố quyết định (`route`)",
        "",
        f"- Kỳ vọng: `{result['route_counts']['expected']}`",
        f"- Dự đoán: `{result['route_counts']['predicted']}`",
        "",
        f"## Danh sách ca sai ({len(result['errors'])})",
        "",
    ]
    if not result["errors"]:
        lines.append("Không có ca sai nào.")
    else:
        lines += [
            "| ID | Nháp sai? | `reason_code` | Sai lệch |",
            "|---|---|---|---|",
        ]
        for err in result["errors"]:
            diff_str = json.dumps(err["mismatches"], ensure_ascii=False)
            if err["error"]:
                diff_str = f"ERROR: {err['error']}"
            lines.append(
                f"| `{err['rfq_id']}` | `{err['is_wrong_draft']}` | "
                f"`{err['reason_code']}` | `{diff_str}` |"
            )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Score DevisMatch predictions JSONL.")
    parser.add_argument("--split", choices=("dev", "challenge", "test"), default="dev")
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--report-prefix", type=Path, default=None)
    parser.add_argument("--excel-csv", type=Path, default=None)
    args = parser.parse_args()

    if args.split == "challenge":
        expected_path = REPO_ROOT / "evaluation" / "challenge" / "challenge_expected.csv"
    else:
        expected_path = REPO_ROOT / "evaluation" / "ground_truth" / f"expected_{args.split}.csv"
    catalog_path = REPO_ROOT / "data" / "catalog" / "catalog.csv"
    pred_path = args.predictions.resolve()
    meta_path = pred_path.with_suffix(".meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else None

    expected = load_expected(expected_path)
    predictions = load_predictions(pred_path)
    catalog_lookup = load_catalog_lookup(catalog_path)
    result = score_predictions(
        expected=expected, predictions=predictions, catalog_lookup=catalog_lookup
    )

    if args.report_prefix is not None:
        prefix = args.report_prefix.resolve()
        prefix.parent.mkdir(parents=True, exist_ok=True)
        json_out = prefix.with_name(prefix.name + "-report.json")
        md_out = prefix.with_name(prefix.name + "-report.md")
        summary_payload = {k: v for k, v in result.items() if k != "excel_rows"}
        summary_payload["meta"] = meta
        json_out.write_text(
            json.dumps(summary_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        md_out.write_text(
            render_markdown(split=args.split, predictions_path=pred_path, meta=meta, result=result),
            encoding="utf-8",
        )

    if args.excel_csv is not None:
        csv_out = args.excel_csv.resolve()
        csv_out.parent.mkdir(parents=True, exist_ok=True)
        with csv_out.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["rfq_id", "route", "sku", "requested", "proposed", "total_eur"],
                lineterminator="\n",
            )
            writer.writeheader()
            writer.writerows(result["excel_rows"])

    compact = {
        "split": args.split,
        "total": result["total"],
        "unique_ids": result["unique_ids"],
        "metrics": result["metrics"],
        "arithmetic_check": {
            "checked": result["arithmetic_check"]["checked"],
            "passed": result["arithmetic_check"]["passed"],
        },
        "errors_count": len(result["errors"]),
        "wrong_draft_ids": [e["rfq_id"] for e in result["errors"] if e["is_wrong_draft"]],
    }
    print(json.dumps(compact, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
