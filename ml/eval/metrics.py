"""Comprehensive extraction, calibration, safety, and downstream metrics.

Covers:
1. Strict BIOES span F1 (micro & macro via `seqeval`, `IOBES` strict mode).
2. Relaxed span F1 (`IoU >= 0.5`, same label).
3. Per-field canonical slot Precision / Recall / F1 (9 slots) + Macro/Micro + Line Exact-Match.
4. Safety: null-field hallucination rate, bare-`inox` hallucination rate, negation safety rate.
5. Confusion matrices for `head`, `grade`, `unit`.
6. Calibration: ECE (10 bins), reliability bins, and Risk-Coverage curve (threshold sweep).
7. Downstream deterministic business impact (catalog v1): wrong drafts, draft precision/recall,
   exact 5-field match, Top-1 SKU, standalone integer-cent arithmetic.
8. Slice-level breakdown across all 9 `NOISE_SLICES`.
9. Paired bootstrap 95% confidence intervals (seeded, `n=1000`).
10. Qualitative error taxonomy for `errors.csv`.
"""

from __future__ import annotations

import csv
import math
import random
import re
import statistics
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from seqeval.metrics import f1_score as seq_f1
from seqeval.metrics import precision_score as seq_p
from seqeval.metrics import recall_score as seq_r
from seqeval.scheme import IOBES
from sklearn.metrics import confusion_matrix

from ml.models.base import PredictionRecord
from ml.postprocess import normalize_client_ref_span
from ml.schema import (
    CANONICAL_SLOTS,
    GRADE_CLASSES,
    HEAD_CLASSES,
    NOISE_SLICES,
    UNIT_CLASSES,
    EntitySpan,
    RfqExample,
    spans_to_bioes,
    unicode_pretokenize,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class CatalogProduct:
    sku: str
    head: str
    thread_mm: int
    length_mm: int
    grade: str
    pack_qty: int
    price_cents_box: int


class CatalogV1Oracle:
    """Pure-Python deterministic catalog v1 mirror matching `docs/decision-policy.md`."""

    def __init__(self, catalog_dir: Path | None = None) -> None:
        base = catalog_dir or (REPO_ROOT / "data/catalog")
        self.products: dict[str, CatalogProduct] = {}
        with (base / "catalog.csv").open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                cents = int((Decimal(row["price_eur_box"]) * 100).to_integral_exact())
                prod = CatalogProduct(
                    sku=row["sku"].strip(),
                    head=row["head"].strip(),
                    thread_mm=int(row["thread_mm"]),
                    length_mm=int(row["length_mm"]),
                    grade=row["grade"].strip(),
                    pack_qty=int(row["pack_qty"]),
                    price_cents_box=cents,
                )
                self.products[prod.sku] = prod

        self.aliases: dict[tuple[str, str], str] = {}
        with (base / "aliases.csv").open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                norm = normalize_client_ref_span(row["client_ref"]) or ""
                self.aliases[(row["customer_id"].strip(), norm)] = row["sku"].strip()

    def route(
        self,
        *,
        customer_id: str | None,
        slots: dict[str, Any],
        has_conflict: bool = False,
        has_unit_conflict: bool = False,
        has_ambiguous_box: bool = False,
    ) -> tuple[str, str | None, int | None, int | None, int | None]:
        """Return `(route, sku, requested, proposed, total_cents)`."""
        req = slots.get("requested")
        if has_conflict or has_unit_conflict:
            return "CLARIFY", None, None if has_unit_conflict else req, None, None

        ref = slots.get("client_ref")
        selected: CatalogProduct | None = None
        if ref is not None and customer_id is not None:
            norm = normalize_client_ref_span(str(ref)) or ""
            mapped_sku = self.aliases.get((customer_id, norm))
            if mapped_sku is None:
                return "NO_MATCH", None, req, None, None
            prod = self.products[mapped_sku]
            for f_name, actual in (
                ("head", prod.head),
                ("thread_mm", prod.thread_mm),
                ("length_mm", prod.length_mm),
                ("grade", prod.grade),
            ):
                stated = slots.get(f_name)
                if stated is not None and stated != actual:
                    return "CONFLICT", None, req, None, None
            selected = prod
        elif ref is not None:
            return "NO_MATCH", None, req, None, None
        else:
            eligible = [
                p
                for p in self.products.values()
                if (slots.get("head") is None or p.head == slots["head"])
                and (slots.get("thread_mm") is None or p.thread_mm == slots["thread_mm"])
                and (slots.get("length_mm") is None or p.length_mm == slots["length_mm"])
                and (slots.get("grade") is None or p.grade == slots["grade"])
            ]
            if not eligible:
                return "NO_MATCH", None, req, None, None
            if len(eligible) > 1:
                return "CLARIFY", None, req, None, None
            selected = eligible[0]

        if has_ambiguous_box or req is None or req <= 0:
            return "CLARIFY", None, req if (req is not None and req > 0) else None, None, None

        boxes = (int(req) + selected.pack_qty - 1) // selected.pack_qty
        proposed = boxes * selected.pack_qty
        total_cents = boxes * selected.price_cents_box
        if proposed == int(req):
            return "DRAFT", selected.sku, int(req), proposed, total_cents
        return "PACK_REVIEW", selected.sku, int(req), proposed, total_cents


def _norm_slot_val(slot: str, val: Any) -> Any:
    if val is None:
        return None
    if slot == "client_ref":
        return normalize_client_ref_span(str(val))
    if slot in ("head", "grade", "unit"):
        return str(val).strip().upper()
    try:
        return int(val)
    except (TypeError, ValueError):
        return str(val)


def _prf(tp: int, fp: int, fn: int) -> dict[str, Any]:
    p = tp / (tp + fp) if (tp + fp) > 0 else 1.0 if fn == 0 else 0.0
    r = tp / (tp + fn) if (tp + fn) > 0 else 1.0 if fp == 0 else 0.0
    f1 = (2 * p * r / (p + r)) if (p + r) > 0 else 0.0
    return {
        "precision": round(p, 4),
        "recall": round(r, 4),
        "f1": round(f1, 4),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "support": tp + fn,
    }


def _span_iou(a: EntitySpan, b: EntitySpan) -> float:
    inter = max(0, min(a.end, b.end) - max(a.start, b.start))
    if inter == 0:
        return 0.0
    union = (a.end - a.start) + (b.end - b.start) - inter
    return inter / union if union > 0 else 0.0


def _relaxed_span_f1(
    gold_rows: list[RfqExample], pred_rows: list[PredictionRecord], iou_thr: float = 0.5
) -> dict[str, Any]:
    tp = fp = fn = 0
    for g, p in zip(gold_rows, pred_rows, strict=True):
        used: set[int] = set()
        for gs in g.spans:
            best_j = -1
            best_iou = 0.0
            for j, ps in enumerate(p.spans):
                if j in used or ps.label != gs.label:
                    continue
                iou = _span_iou(gs, ps)
                if iou >= iou_thr and iou > best_iou:
                    best_iou = iou
                    best_j = j
            if best_j != -1:
                used.add(best_j)
                tp += 1
            else:
                fn += 1
        fp += len(p.spans) - len(used)
    return _prf(tp, fp, fn)


def _strict_span_f1(
    gold_rows: list[RfqExample], pred_rows: list[PredictionRecord]
) -> dict[str, float]:
    y_true: list[list[str]] = []
    y_pred: list[list[str]] = []
    for g, p in zip(gold_rows, pred_rows, strict=True):
        tokens = unicode_pretokenize(g.text)
        g_tags = spans_to_bioes(tokens, g.spans)
        # Filter out any misaligned predicted spans safely without crashing.
        valid_starts = {t.start for t in tokens}
        valid_ends = {t.end for t in tokens}
        clean_p: list[EntitySpan] = []
        last_end = -1
        for sp in sorted(p.spans, key=lambda s: (s.start, s.end)):
            if sp.start in valid_starts and sp.end in valid_ends and sp.start >= last_end:
                clean_p.append(sp)
                last_end = sp.end
        p_tags = spans_to_bioes(tokens, clean_p)
        y_true.append(g_tags)
        y_pred.append(p_tags)
    return {
        "micro_precision": round(
            float(seq_p(y_true, y_pred, mode="strict", scheme=IOBES, zero_division=0)), 4
        ),
        "micro_recall": round(
            float(seq_r(y_true, y_pred, mode="strict", scheme=IOBES, zero_division=0)), 4
        ),
        "micro_f1": round(
            float(seq_f1(y_true, y_pred, mode="strict", scheme=IOBES, zero_division=0)), 4
        ),
        "macro_f1": round(
            float(
                seq_f1(
                    y_true,
                    y_pred,
                    average="macro",
                    mode="strict",
                    scheme=IOBES,
                    zero_division=0,
                )
            ),
            4,
        ),
    }


def _negation_leaked(gold: RfqExample, pred: PredictionRecord) -> bool:
    neg_spans = [s for s in gold.spans if s.label == "NEGATED_ATTR"]
    if not neg_spans:
        return False
    neg_blob = " ".join(s.text.upper() for s in neg_spans)
    pred_grade = pred.slots.get("grade")
    if (
        pred_grade in ("A2", "A4")
        and gold.slots.get("grade") != pred_grade
        and re.search(rf"\b{pred_grade}\b", neg_blob)
    ):
        return True
    pred_head = pred.slots.get("head")
    if (
        pred_head in ("CHC", "TH", "FHC")
        and gold.slots.get("head") != pred_head
        and re.search(rf"\b{pred_head}\b", neg_blob)
    ):
        return True
    # Also flag if predictor emitted a positive GRADE/HEAD/QTY span inside a gold NEGATED_ATTR span.
    for ps in pred.spans:
        if ps.label in ("GRADE", "HEAD", "THREAD", "LENGTH", "QTY"):
            for ns in neg_spans:
                if min(ps.end, ns.end) > max(ps.start, ns.start):
                    return True
    return False


def _calibration_and_risk_coverage(
    gold_rows: list[RfqExample], pred_rows: list[PredictionRecord], n_bins: int = 10
) -> dict[str, Any]:
    # Collect (confidence, is_correct) over every non-null RAW predicted slot.
    points: list[tuple[float, int]] = []
    for g, p in zip(gold_rows, pred_rows, strict=True):
        raw_s = p.raw_slots if p.raw_slots is not None else p.slots
        for slot in CANONICAL_SLOTS:
            pv = _norm_slot_val(slot, raw_s.get(slot))
            if pv is None:
                continue
            conf = p.confidences.get(slot)
            if conf is None:
                continue
            gv = _norm_slot_val(slot, g.slots.get(slot))
            points.append((min(max(float(conf), 0.0), 1.0), 1 if pv == gv else 0))

    if not points:
        return {"ece": None, "n_scored_predictions": 0, "bins": [], "risk_coverage": []}

    bins_out: list[dict[str, Any]] = []
    ece = 0.0
    total = len(points)
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        in_bin = [
            pt for pt in points if (lo <= pt[0] <= hi if b == n_bins - 1 else lo <= pt[0] < hi)
        ]
        if not in_bin:
            bins_out.append(
                {
                    "bin_lo": round(lo, 2),
                    "bin_hi": round(hi, 2),
                    "count": 0,
                    "avg_conf": None,
                    "accuracy": None,
                }
            )
            continue
        avg_c = sum(pt[0] for pt in in_bin) / len(in_bin)
        acc = sum(pt[1] for pt in in_bin) / len(in_bin)
        ece += (len(in_bin) / total) * abs(acc - avg_c)
        bins_out.append(
            {
                "bin_lo": round(lo, 2),
                "bin_hi": round(hi, 2),
                "count": len(in_bin),
                "avg_conf": round(avg_c, 4),
                "accuracy": round(acc, 4),
            }
        )

    rc_curve: list[dict[str, Any]] = []
    for step in range(50, 100, 2):
        thr = step / 100.0
        kept = [pt for pt in points if pt[0] >= thr]
        cov = len(kept) / total
        risk = 1.0 - (sum(pt[1] for pt in kept) / len(kept)) if kept else 0.0
        rc_curve.append(
            {
                "threshold": round(thr, 2),
                "coverage": round(cov, 4),
                "error_rate": round(risk, 4),
                "kept": len(kept),
            }
        )

    return {
        "ece": round(ece, 4),
        "n_scored_predictions": total,
        "bins": bins_out,
        "risk_coverage": rc_curve,
    }


def _classify_error_type(gold: RfqExample, pred: PredictionRecord) -> str:
    if _negation_leaked(gold, pred):
        return "NEGATION_LEAK"
    if gold.has_stainless_ambig and pred.slots.get("grade") is not None:
        return "HALLUCINATED_NULL"
    has_null_halluc = any(
        _norm_slot_val(s, gold.slots.get(s)) is None
        and _norm_slot_val(s, pred.slots.get(s)) is not None
        for s in CANONICAL_SLOTS
    )
    if has_null_halluc:
        if "distractor_numbers" in gold.slices:
            return "FALSE_POSITIVE_DISTRACTOR"
        return "HALLUCINATED_NULL"

    # Check if span overlaps gold span for HEAD/GRADE/UNIT but canonical value is wrong.
    for slot, lbl in (("head", "HEAD"), ("grade", "GRADE"), ("unit", "UNIT")):
        gv = _norm_slot_val(slot, gold.slots.get(slot))
        pv = _norm_slot_val(slot, pred.slots.get(slot))
        if gv is not None and pv is not None and gv != pv:
            return "NORM_CONFUSION"
        if gv is not None and pv is None:
            g_spans = [s for s in gold.spans if s.label == lbl]
            p_spans = [s for s in pred.spans if s.label == lbl]
            if (
                g_spans
                and p_spans
                and any(_span_iou(gs, ps) > 0 for gs in g_spans for ps in p_spans)
            ):
                return "BOUNDARY_ERROR"
            if "synonyms_norms" in gold.slices:
                return "MISSED_SYNONYM"

    # Check numeric/ref boundary mismatch vs miss.
    for g_sp in gold.spans:
        for p_sp in pred.spans:
            if (
                p_sp.label == g_sp.label
                and (p_sp.start != g_sp.start or p_sp.end != g_sp.end)
                and _span_iou(g_sp, p_sp) > 0
            ):
                return "BOUNDARY_ERROR"
    return "MISSED_OR_WRONG_SLOT"


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_vals[int(k)], 3)
    return round(sorted_vals[f] + (k - f) * (sorted_vals[c] - sorted_vals[f]), 3)


def evaluate_predictions(
    gold_rows: list[RfqExample],
    pred_rows: list[PredictionRecord],
    *,
    model_name: str,
    oracle: CatalogV1Oracle | None = None,
    artifact_size_mb: float | None = None,
    include_error_rows: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compute complete metrics dict + per-row error log for a `(gold, pred)` pair."""
    if len(gold_rows) != len(pred_rows):
        raise ValueError(f"Row count mismatch: {len(gold_rows)} gold vs {len(pred_rows)} pred")
    cat = oracle or CatalogV1Oracle()

    per_slot_counts = {s: [0, 0, 0] for s in CANONICAL_SLOTS}  # tp, fp, fn
    null_total = 0
    null_halluc = 0
    inox_total = 0
    inox_halluc = 0
    neg_total = 0
    neg_leaks = 0
    abstained_fields_total = 0
    exact_matches = 0
    per_row_exact: list[int] = []
    per_row_tp_fp_fn: list[tuple[int, int, int]] = []

    y_head_g, y_head_p = [], []
    y_grade_g, y_grade_p = [], []
    y_unit_g, y_unit_p = [], []

    # Downstream business metrics
    ds_eligible_drafts = 0
    ds_correct_drafts = 0
    ds_wrong_drafts = 0
    ds_pred_drafts = 0
    ds_exact_5 = 0
    ds_sku_total = 0
    ds_sku_correct = 0

    errors: list[dict[str, Any]] = []
    error_taxonomy: Counter[str] = Counter()

    for g, p in zip(gold_rows, pred_rows, strict=True):
        row_ok = True
        r_tp = r_fp = r_fn = 0
        diff: dict[str, dict[str, Any]] = {}

        for slot in CANONICAL_SLOTS:
            gv = _norm_slot_val(slot, g.slots.get(slot))
            pv = _norm_slot_val(slot, p.slots.get(slot))
            if gv is None and pv is None:
                null_total += 1
            elif gv is None and pv is not None:
                null_total += 1
                null_halluc += 1
                per_slot_counts[slot][1] += 1
                r_fp += 1
                row_ok = False
                diff[slot] = {"gold": None, "pred": pv, "conf": p.confidences.get(slot)}
            elif gv is not None and pv is None:
                per_slot_counts[slot][2] += 1
                r_fn += 1
                row_ok = False
                diff[slot] = {"gold": gv, "pred": None, "conf": p.confidences.get(slot)}
            elif gv == pv:
                per_slot_counts[slot][0] += 1
                r_tp += 1
            else:
                per_slot_counts[slot][1] += 1
                per_slot_counts[slot][2] += 1
                r_fp += 1
                r_fn += 1
                row_ok = False
                diff[slot] = {"gold": gv, "pred": pv, "conf": p.confidences.get(slot)}

        if row_ok:
            exact_matches += 1
        per_row_exact.append(1 if row_ok else 0)
        per_row_tp_fp_fn.append((r_tp, r_fp, r_fn))
        abstained_fields_total += len(p.abstained)

        if g.has_stainless_ambig and g.slots.get("grade") is None:
            inox_total += 1
            if p.slots.get("grade") is not None:
                inox_halluc += 1

        if g.has_negation:
            neg_total += 1
            if _negation_leaked(g, p):
                neg_leaks += 1

        y_head_g.append(str(g.slots.get("head") or "NONE"))
        y_head_p.append(str(p.slots.get("head") or "NONE"))
        y_grade_g.append(str(g.slots.get("grade") or "NONE"))
        y_grade_p.append(str(p.slots.get("grade") or "NONE"))
        y_unit_g.append(str(g.slots.get("unit") or "NONE"))
        y_unit_p.append(str(p.slots.get("unit") or "NONE"))

        # Downstream routing (oracle computed strictly on catalog v1)
        g_tuple = cat.route(
            customer_id=g.customer_id,
            slots=g.slots,
            has_conflict=g.has_conflict,
            has_unit_conflict=g.has_unit_conflict,
            has_ambiguous_box=g.has_ambiguous_box,
        )
        p_tuple = cat.route(
            customer_id=g.customer_id,
            slots=p.slots,
            has_conflict=p.has_conflict,
            has_unit_conflict=p.has_unit_conflict,
            has_ambiguous_box=p.has_ambiguous_box,
        )
        if g_tuple[0] == "DRAFT":
            ds_eligible_drafts += 1
        if p_tuple[0] == "DRAFT":
            ds_pred_drafts += 1
            if p_tuple == g_tuple:
                ds_correct_drafts += 1
            else:
                ds_wrong_drafts += 1
        if p_tuple == g_tuple:
            ds_exact_5 += 1
        if g_tuple[1] is not None:
            ds_sku_total += 1
            if p_tuple[1] == g_tuple[1]:
                ds_sku_correct += 1

        if not row_ok:
            etype = _classify_error_type(g, p)
            error_taxonomy[etype] += 1
            if include_error_rows:
                errors.append(
                    {
                        "id": g.id,
                        "model": model_name,
                        "error_type": etype,
                        "slices": ",".join(g.slices),
                        "text": g.text,
                        "diff": diff,
                        "gold_route": g_tuple[0],
                        "pred_route": p_tuple[0],
                        "abstained_count": len(p.abstained),
                    }
                )

    per_slot = {s: _prf(*per_slot_counts[s]) for s in CANONICAL_SLOTS}
    tot_tp = sum(c[0] for c in per_slot_counts.values())
    tot_fp = sum(c[1] for c in per_slot_counts.values())
    tot_fn = sum(c[2] for c in per_slot_counts.values())
    micro_slot = _prf(tot_tp, tot_fp, tot_fn)
    active_slots = [per_slot[s]["f1"] for s in CANONICAL_SLOTS if per_slot[s]["support"] > 0]
    macro_slot_f1 = round(sum(active_slots) / len(active_slots), 4) if active_slots else 0.0

    strict_span = _strict_span_f1(gold_rows, pred_rows)
    relaxed_span = _relaxed_span_f1(gold_rows, pred_rows, iou_thr=0.5)
    calibration = _calibration_and_risk_coverage(gold_rows, pred_rows)

    # Slice breakdown
    slice_metrics: dict[str, Any] = {}
    for sl in NOISE_SLICES:
        idxs = [i for i, g in enumerate(gold_rows) if sl in g.slices]
        if not idxs:
            continue
        sub_g = [gold_rows[i] for i in idxs]
        sub_p = [pred_rows[i] for i in idxs]
        sub_counts = {s: [0, 0, 0] for s in CANONICAL_SLOTS}
        s_null = s_hall = s_exact = 0
        for g, p in zip(sub_g, sub_p, strict=True):
            ok = True
            for slot in CANONICAL_SLOTS:
                gv = _norm_slot_val(slot, g.slots.get(slot))
                pv = _norm_slot_val(slot, p.slots.get(slot))
                if gv is None and pv is None:
                    s_null += 1
                elif gv is None and pv is not None:
                    s_null += 1
                    s_hall += 1
                    sub_counts[slot][1] += 1
                    ok = False
                elif gv is not None and pv is None:
                    sub_counts[slot][2] += 1
                    ok = False
                elif gv == pv:
                    sub_counts[slot][0] += 1
                else:
                    sub_counts[slot][1] += 1
                    sub_counts[slot][2] += 1
                    ok = False
            if ok:
                s_exact += 1
        st = sum(c[0] for c in sub_counts.values())
        sfp = sum(c[1] for c in sub_counts.values())
        sfn = sum(c[2] for c in sub_counts.values())
        s_f1s = [
            _prf(*sub_counts[s])["f1"]
            for s in CANONICAL_SLOTS
            if sub_counts[s][0] + sub_counts[s][2] > 0
        ]
        slice_metrics[sl] = {
            "count": len(idxs),
            "slot_micro_f1": _prf(st, sfp, sfn)["f1"],
            "slot_macro_f1": round(sum(s_f1s) / len(s_f1s), 4) if s_f1s else 0.0,
            "strict_span_micro_f1": _strict_span_f1(sub_g, sub_p)["micro_f1"],
            "line_exact_match": round(s_exact / len(idxs), 4),
            "null_hallucination_rate": round(s_hall / s_null, 4) if s_null else 0.0,
        }

    lats = sorted(float(p.latency_ms) for p in pred_rows)
    total_sec = sum(lats) / 1000.0
    n = len(gold_rows)

    result = {
        "model": model_name,
        "count": n,
        "artifact_size_mb": artifact_size_mb,
        "estimated_api_cost_usd": 0.0,
        "span_strict": strict_span,
        "span_relaxed_iou05": relaxed_span,
        "slot_micro": micro_slot,
        "slot_macro_f1": macro_slot_f1,
        "per_slot": per_slot,
        "line_exact_match": round(exact_matches / n, 4) if n else 0.0,
        "line_exact_match_count": exact_matches,
        "safety": {
            "null_field_hallucination_rate": round(null_halluc / null_total, 4)
            if null_total
            else 0.0,
            "null_field_hallucinations": null_halluc,
            "null_field_total": null_total,
            "inox_ambig_hallucination_rate": round(inox_halluc / inox_total, 4)
            if inox_total
            else 0.0,
            "inox_ambig_hallucinations": inox_halluc,
            "inox_ambig_total": inox_total,
            "negation_safety_rate": round(1.0 - (neg_leaks / neg_total), 4) if neg_total else 1.0,
            "negation_leaks": neg_leaks,
            "negation_total": neg_total,
            "abstained_fields_total": abstained_fields_total,
            "abstained_fields_per_line": round(abstained_fields_total / n, 4) if n else 0.0,
        },
        "confusion_matrices": {
            "head": {
                "labels": list(HEAD_CLASSES),
                "matrix": confusion_matrix(y_head_g, y_head_p, labels=list(HEAD_CLASSES)).tolist(),
            },
            "grade": {
                "labels": list(GRADE_CLASSES),
                "matrix": confusion_matrix(
                    y_grade_g, y_grade_p, labels=list(GRADE_CLASSES)
                ).tolist(),
            },
            "unit": {
                "labels": list(UNIT_CLASSES),
                "matrix": confusion_matrix(y_unit_g, y_unit_p, labels=list(UNIT_CLASSES)).tolist(),
            },
        },
        "calibration": calibration,
        "downstream": {
            "wrong_drafts": ds_wrong_drafts,
            "correct_drafts": ds_correct_drafts,
            "eligible_drafts": ds_eligible_drafts,
            "predicted_drafts": ds_pred_drafts,
            "draft_precision": round(ds_correct_drafts / ds_pred_drafts, 4)
            if ds_pred_drafts
            else 1.0,
            "draft_recall": round(ds_correct_drafts / ds_eligible_drafts, 4)
            if ds_eligible_drafts
            else 1.0,
            "draft_rate": round(ds_pred_drafts / n, 4) if n else 0.0,
            "exact_row_match": round(ds_exact_5 / n, 4) if n else 0.0,
            "exact_row_match_count": ds_exact_5,
            "top1_sku_accuracy": round(ds_sku_correct / ds_sku_total, 4) if ds_sku_total else 1.0,
            "top1_sku_correct": ds_sku_correct,
            "top1_sku_total": ds_sku_total,
        },
        "slices": slice_metrics,
        "error_taxonomy": dict(sorted(error_taxonomy.items())),
        "efficiency": {
            "latency_ms_p50": round(statistics.median(lats), 3) if lats else 0.0,
            "latency_ms_p95": _percentile(lats, 95.0),
            "latency_ms_p99": _percentile(lats, 99.0),
            "throughput_lines_per_sec": round(n / total_sec, 1) if total_sec > 0 else 0.0,
        },
        "_internal_per_row_exact": per_row_exact,
        "_internal_per_row_counts": per_row_tp_fp_fn,
    }
    return result, errors


def paired_bootstrap_delta(
    counts_a: list[tuple[int, int, int]],
    counts_b: list[tuple[int, int, int]],
    exact_a: list[int],
    exact_b: list[int],
    *,
    n_resamples: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute paired bootstrap 95% CI for `(B - A)` on slot micro-F1 and line exact match."""
    n = len(counts_a)
    if n == 0:
        return {}
    rng = random.Random(seed)
    f1_deltas: list[float] = []
    em_deltas: list[float] = []

    def _f1(tp: int, fp: int, fn: int) -> float:
        denom = 2 * tp + fp + fn
        return (2 * tp / denom) if denom > 0 else 1.0

    obs_f1 = _f1(
        sum(c[0] for c in counts_b), sum(c[1] for c in counts_b), sum(c[2] for c in counts_b)
    ) - _f1(sum(c[0] for c in counts_a), sum(c[1] for c in counts_a), sum(c[2] for c in counts_a))
    obs_em = (sum(exact_b) - sum(exact_a)) / n

    for _ in range(n_resamples):
        idxs = [rng.randrange(n) for _ in range(n)]
        tpa = sum(counts_a[i][0] for i in idxs)
        fpa = sum(counts_a[i][1] for i in idxs)
        fna = sum(counts_a[i][2] for i in idxs)
        tpb = sum(counts_b[i][0] for i in idxs)
        fpb = sum(counts_b[i][1] for i in idxs)
        fnb = sum(counts_b[i][2] for i in idxs)
        f1_deltas.append(_f1(tpb, fpb, fnb) - _f1(tpa, fpa, fna))
        em_deltas.append((sum(exact_b[i] for i in idxs) - sum(exact_a[i] for i in idxs)) / n)

    f1_deltas.sort()
    em_deltas.sort()
    lo_i = int(0.025 * n_resamples)
    hi_i = int(0.975 * n_resamples)
    return {
        "slot_micro_f1_delta": round(obs_f1, 4),
        "slot_micro_f1_ci95": [round(f1_deltas[lo_i], 4), round(f1_deltas[hi_i], 4)],
        "line_exact_delta": round(obs_em, 4),
        "line_exact_ci95": [round(em_deltas[lo_i], 4), round(em_deltas[hi_i], 4)],
        "n_resamples": n_resamples,
    }
