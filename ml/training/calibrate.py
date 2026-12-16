"""Fit Temperature Scaling & per-field selective-prediction thresholds on `dev_synth`.

Optimizes:
1. `head_temperatures` (`HEAD`, `GRADE`, `UNIT`): scalar `T > 0` minimizing NLL on gold spans.
2. `crf_temperature`: scalar `T > 0` minimizing slot-level ECE + NLL on `dev_synth`.
3. `thresholds[slot]`: per-field minimum calibrated confidence in `[0.50, 0.99]` targeting
   **0 wrong drafts** (hard constraint on `dev_synth`) with maximum coverage.

Writes `calibration.json` directly into the model bundle directory and updates `manifest.json`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from scipy.optimize import minimize_scalar

from ml.eval.metrics import CatalogV1Oracle, _calibration_and_risk_coverage, _norm_slot_val
from ml.models.base import PredictionRecord
from ml.models.onnx_runtime import (
    OnnxBiLstmCrfPredictor,
    OnnxTransformerMtlPredictor,
    _decode_word_outputs,
)
from ml.postprocess import assemble_slots_from_spans
from ml.schema import (
    CANONICAL_SLOTS,
    GRADE2ID,
    HEAD2ID,
    UNIT2ID,
    RfqExample,
    read_jsonl,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _fit_temperature_logits(logits: np.ndarray, labels: np.ndarray) -> float:
    if len(labels) < 10:
        return 1.0

    def _nll(temp: float) -> float:
        scaled = logits / temp
        scaled = scaled - np.max(scaled, axis=1, keepdims=True)
        log_p = scaled - np.log(np.sum(np.exp(scaled), axis=1, keepdims=True))
        return float(-np.mean(log_p[np.arange(len(labels)), labels]))

    res = minimize_scalar(_nll, bounds=(0.25, 6.0), method="bounded")
    return round(float(res.x), 4)


def _fit_crf_temperature(
    raw_cache: list[tuple[RfqExample, Any, np.ndarray, np.ndarray]],
    crf_params: dict[str, np.ndarray],
    span_heads: dict[str, np.ndarray],
    head_temps: dict[str, float],
) -> tuple[float, float, float]:
    """Grid-search `crf_temperature` minimizing slot-level ECE + NLL on `dev_synth`."""
    candidates = [0.6, 0.8, 1.0, 1.25, 1.5, 1.8, 2.2, 2.8, 3.5, 4.5]
    best_t = 1.0
    best_score = float("inf")
    ece_before = 0.0
    ece_after = 0.0

    for temp in candidates:
        cal_tmp = {"crf_temperature": temp, "head_temperatures": head_temps, "thresholds": {}}
        preds: list[PredictionRecord] = []
        gold_rows: list[RfqExample] = []
        nll_sum = 0.0
        n_pts = 0
        for ex, toks, em, hid in raw_cache:
            if not toks:
                continue
            enriched, assembled, raw_assembled = _decode_word_outputs(
                ex.text,
                toks,
                em,
                hid,
                crf_params,
                span_heads,
                calibration=cal_tmp,
                apply_calibration=True,
            )
            preds.append(
                PredictionRecord(
                    id=ex.id,
                    text=ex.text,
                    spans=enriched,
                    slots=assembled.slots,
                    raw_slots=raw_assembled.slots,
                    confidences=raw_assembled.confidences,
                )
            )
            gold_rows.append(ex)
            for slot in CANONICAL_SLOTS:
                pv = _norm_slot_val(slot, raw_assembled.slots.get(slot))
                if pv is None:
                    continue
                conf = raw_assembled.confidences.get(slot)
                if conf is None:
                    continue
                gv = _norm_slot_val(slot, ex.slots.get(slot))
                p_clamped = min(max(float(conf), 1e-5), 1.0 - 1e-5)
                y = 1.0 if pv == gv else 0.0
                nll_sum += -(y * np.log(p_clamped) + (1.0 - y) * np.log(1.0 - p_clamped))
                n_pts += 1

        cal_stats = _calibration_and_risk_coverage(gold_rows, preds)
        ece = float(cal_stats["ece"] or 0.0)
        if temp == 1.0:
            ece_before = ece
        score = (nll_sum / max(n_pts, 1)) + 0.5 * ece
        if score < best_score:
            best_score = score
            best_t = temp
            ece_after = ece

    return round(best_t, 4), round(ece_before, 4), round(ece_after, 4)


def calibrate_bundle(
    bundle_dir: Path,
    dev_path: Path,
    *,
    max_per_field_error: float = 0.015,
    prefer_int8: bool = True,
) -> dict[str, Any]:
    manifest_path = bundle_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    family = manifest.get("model_family", "transformer_mtl")
    dev_rows = [RfqExample.from_dict(r) for r in read_jsonl(dev_path)]

    predictor: OnnxBiLstmCrfPredictor | OnnxTransformerMtlPredictor
    if family == "bilstm_crf":
        predictor = OnnxBiLstmCrfPredictor(
            bundle_dir, prefer_int8=prefer_int8, apply_calibration=False
        )
    else:
        predictor = OnnxTransformerMtlPredictor(
            bundle_dir, prefer_int8=prefer_int8, apply_calibration=False
        )

    raw_cache = []
    logits_by_task: dict[str, list[np.ndarray]] = {"HEAD": [], "GRADE": [], "UNIT": []}
    labels_by_task: dict[str, list[int]] = {"HEAD": [], "GRADE": [], "UNIT": []}
    head_meta = {
        "HEAD": ("head_w", "head_b", HEAD2ID),
        "GRADE": ("grade_w", "grade_b", GRADE2ID),
        "UNIT": ("unit_w", "unit_b", UNIT2ID),
    }

    for ex in dev_rows:
        toks, em, hid = predictor.forward_raw(ex.text)
        raw_cache.append((ex, toks, em, hid))
        if not toks:
            continue
        start_to_idx = {t.start: i for i, t in enumerate(toks)}
        end_to_idx = {t.end: i for i, t in enumerate(toks)}
        for sp in ex.spans:
            if sp.start not in start_to_idx or sp.end not in end_to_idx:
                continue
            i0, i1 = start_to_idx[sp.start], end_to_idx[sp.end]
            pooled = hid[i0 : i1 + 1].mean(axis=0).astype(np.float32)
            task = "GRADE" if sp.label == "MATERIAL_AMBIG" else sp.label
            if task not in head_meta:
                continue
            wk, bk, c2i = head_meta[task]
            canon = "NONE" if sp.label == "MATERIAL_AMBIG" else sp.canonical
            if canon not in c2i:
                continue
            logits_by_task[task].append(
                pooled @ predictor.span_heads[wk].T + predictor.span_heads[bk]
            )
            labels_by_task[task].append(c2i[str(canon)])

    head_temps = {
        t: _fit_temperature_logits(
            np.asarray(logits_by_task[t], dtype=np.float64),
            np.asarray(labels_by_task[t], dtype=np.int64),
        )
        if logits_by_task[t]
        else 1.0
        for t in ("HEAD", "GRADE", "UNIT")
    }

    crf_temp, ece_before, ece_after = _fit_crf_temperature(
        raw_cache, predictor.crf_params, predictor.span_heads, head_temps
    )

    # Decode once with fitted temperatures (no thresholds) to select per-field thresholds.
    cal_temp_only = {"crf_temperature": crf_temp, "head_temperatures": head_temps, "thresholds": {}}
    decoded_spans = []
    slot_pts: dict[str, list[tuple[float, int]]] = {s: [] for s in CANONICAL_SLOTS}
    for ex, toks, em, hid in raw_cache:
        if not toks:
            decoded_spans.append([])
            continue
        enriched, _, raw_assembled = _decode_word_outputs(
            ex.text,
            toks,
            em,
            hid,
            predictor.crf_params,
            predictor.span_heads,
            calibration=cal_temp_only,
            apply_calibration=True,
        )
        decoded_spans.append(enriched)
        for slot in CANONICAL_SLOTS:
            pv = _norm_slot_val(slot, raw_assembled.slots.get(slot))
            if pv is None:
                continue
            conf = raw_assembled.confidences.get(slot)
            if conf is None:
                continue
            gv = _norm_slot_val(slot, ex.slots.get(slot))
            slot_pts[slot].append((float(conf), 1 if pv == gv else 0))

    # Step 1: lowest per-field threshold keeping field error <= max_per_field_error
    # while preserving >= 97% slot coverage (never over-abstaining healthy slots).
    thresholds: dict[str, float] = {}
    for slot in CANONICAL_SLOTS:
        pts = slot_pts[slot]
        chosen = 0.50
        n_total = len(pts)
        for step in range(50, 91):
            thr = step / 100.0
            kept = [pt for pt in pts if pt[0] >= thr]
            if not kept or (n_total > 0 and len(kept) / n_total < 0.97):
                break
            err = 1.0 - (sum(pt[1] for pt in kept) / len(kept))
            if err <= max_per_field_error:
                chosen = thr
                break
        thresholds[slot] = round(chosen, 2)

    # Step 2: greedily tighten the guilty slot threshold until wrong_drafts == 0 on dev_synth.
    oracle = CatalogV1Oracle()
    for _ in range(120):
        wrong_fields: dict[str, list[float]] = {}
        wrong_count = 0
        for (ex, _toks, _em, _hid), spans in zip(raw_cache, decoded_spans, strict=True):
            assembled = assemble_slots_from_spans(spans, thresholds=thresholds)
            g_t = oracle.route(
                customer_id=ex.customer_id,
                slots=ex.slots,
                has_conflict=ex.has_conflict,
                has_unit_conflict=ex.has_unit_conflict,
                has_ambiguous_box=ex.has_ambiguous_box,
            )
            p_t = oracle.route(
                customer_id=ex.customer_id,
                slots=assembled.slots,
                has_conflict=assembled.has_conflict,
                has_unit_conflict=assembled.has_unit_conflict,
                has_ambiguous_box=assembled.has_ambiguous_box,
            )
            if p_t[0] == "DRAFT" and p_t != g_t:
                wrong_count += 1
                for slot in ("client_ref", "head", "thread_mm", "length_mm", "grade", "requested"):
                    gv = _norm_slot_val(slot, ex.slots.get(slot))
                    pv = _norm_slot_val(slot, assembled.slots.get(slot))
                    if pv is not None and pv != gv:
                        c = assembled.confidences.get(slot, 1.0)
                        wrong_fields.setdefault(slot, []).append(float(c))
        if wrong_count == 0 or not wrong_fields:
            break
        # Bump threshold of the slot whose worst wrong draft has the smallest required bump.
        best_slot = None
        best_new_thr = 1.0
        for sl, confs in wrong_fields.items():
            cand_thr = min(0.999, round(max(confs) + 0.005, 4))
            if cand_thr < best_new_thr and cand_thr > thresholds[sl]:
                best_new_thr = cand_thr
                best_slot = sl
        if best_slot is None:
            # Uniformly bump all safety-critical slots slightly if at 0.999 ceiling.
            for sl in ("client_ref", "head", "thread_mm", "length_mm", "grade", "requested"):
                thresholds[sl] = min(0.999, round(thresholds[sl] + 0.005, 4))
            break
        thresholds[best_slot] = best_new_thr

    cal_payload = {
        "calibration_version": "temp_scaling_v1",
        "fitted_at_utc": datetime.now(UTC).isoformat(),
        "dev_dataset_sha256": hashlib.sha256(dev_path.read_bytes()).hexdigest(),
        "dev_examples": len(dev_rows),
        "crf_temperature": crf_temp,
        "head_temperatures": head_temps,
        "ece_before_dev": ece_before,
        "ece_after_dev": ece_after,
        "max_per_field_error_target": max_per_field_error,
        "thresholds": thresholds,
    }
    cal_path = bundle_dir / "calibration.json"
    cal_path.write_text(json.dumps(cal_payload, indent=2) + "\n", encoding="utf-8")

    manifest.setdefault("files", {})["calibration.json"] = hashlib.sha256(
        cal_path.read_bytes()
    ).hexdigest()
    manifest["calibration_version"] = cal_payload["calibration_version"]
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return cal_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Fit temperature scaling & thresholds on dev.")
    parser.add_argument("--bundle-dir", type=Path, required=True)
    parser.add_argument(
        "--dev-path", type=Path, default=REPO_ROOT / "ml/data/datasets/generated/dev_synth.jsonl"
    )
    parser.add_argument("--max-field-error", type=float, default=0.015)
    parser.add_argument("--fp32", action="store_true")
    args = parser.parse_args()

    res = calibrate_bundle(
        args.bundle_dir.resolve(),
        args.dev_path.resolve(),
        max_per_field_error=args.max_field_error,
        prefer_int8=not args.fp32,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
