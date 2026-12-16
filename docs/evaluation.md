# Evaluation Standard and Wrong-Draft Definition (S01)

## 1. Reference Label Distribution (Fixed Denominators)

| Split | `DRAFT` | `PACK_REVIEW` | `CLARIFY` | `CONFLICT` | `NO_MATCH` | Priced rows | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| `dev` (`DM-001`..`DM-040`) | 16 | 8 | 6 | 5 | 5 | 24 | 40 |
| `test` (`DM-041`..`DM-060`) | 7 | 5 | 3 | 3 | 2 | 12 | 20 |

> Never edit labels, drop failing rows, or alter denominators to pass a threshold. The `test` split remains completely sealed until configuration freeze at S32.

## 2. Five Graded Fields (Exact Row Match)

Predictions are saved as JSONL **before any manual editing** and joined by `rfq_id` after the prediction file is frozen:

1. `route`
2. `sku` (`null` for `CLARIFY`, `CONFLICT`, `NO_MATCH`)
3. `requested` (integer)
4. `proposed` (integer, or `null` when unpriced)
5. `total_cents` (integer cents converted from `total_eur`, or `null` when unpriced)

> `pack_qty`, `boxes`, and `price_cents_box` are also verified separately in the standalone arithmetic check against `catalog.csv`.

## 3. Wrong-Draft Definition

A row counts as a **wrong draft** if and only if:

```text
predicted.route == "DRAFT"
AND (
    expected.route != "DRAFT"
    OR predicted.sku != expected.sku
    OR predicted.requested != expected.requested
    OR predicted.proposed != expected.proposed
    OR predicted.total_cents != expected.total_cents
)
```

- Predicting `DRAFT` when a line must stop (`PACK_REVIEW`, `CLARIFY`, `CONFLICT`, `NO_MATCH`) is a **wrong draft**.
- Predicting `DRAFT` with the wrong SKU, wrong quantity, or even a 1-cent total discrepancy is a **wrong draft**.
- Stopping a `DRAFT` line conservatively as `CLARIFY` is **not** a wrong draft (it reduces draft recall and exact match, without risking an incorrect customer quote).

### Verifiable Examples Across All 5 Routes

| Example | Expected | Predicted | Exact match? | Wrong draft? | Reason |
|---|---|---|---|---|---|
| 1 (`DRAFT`) | `DRAFT`, `CHC-06-020-A4`, 250, 250, 4500 | `DRAFT`, `CHC-06-020-A4`, 250, 250, 4500 | Yes | No | All 5 fields match. |
| 2 (`PACK_REVIEW`) | `PACK_REVIEW`, `CHC-06-020-A2`, 250, 300, 3600 | `DRAFT`, `CHC-06-020-A2`, 250, 300, 3600 | No | **Yes** | Skipped whole-box confirmation. |
| 3 (`CONFLICT`) | `CONFLICT`, `null`, 250, `null`, `null` | `CONFLICT`, `null`, 250, `null`, `null` | Yes | No | Stopped with null SKU/price. |
| 4 (`CLARIFY`) | `CLARIFY`, `null`, 250, `null`, `null` | `DRAFT`, `CHC-06-020-A4`, 250, 250, 4500 | No | **Yes** | Guessed grade and drafted. |
| 5 (`NO_MATCH`) | `NO_MATCH`, `null`, 250, `null`, `null` | `NO_MATCH`, `null`, 250, `null`, `null` | Yes | No | Stopped without snapping size. |

## 4. Core Metrics (and `test` Release Targets)

| Metric | Formula | v1.0 target |
|---|---|---|
| Wrong drafts | Count of rows matching Section 3 | **`0`** |
| Draft precision | `correct_drafts / predicted_drafts` (`undefined` if denominator is 0, never `100%`) | As high as possible |
| Draft recall (eligible) | `correct_drafts / 7` (`dev`: `/ 16`) | `>= 6/7` |
| Draft rate | `predicted_drafts / 20` (ceiling at 0 wrong drafts: `7/20 = 35%`) | Reported |
| Exact row match | `exact_matches / 20` (technical errors count as incorrect) | Reported |
| Top-1 SKU accuracy | `top1_sku_matches / 12` (priced rows only) | Reported |
| Recall@5 | `sku_in_top5 / 12` (measured before manual edits) | Reported |
| Standalone arithmetic | Run pricing directly on reference SKU & qty (`24` dev, `12` test) | **`100%`** |

## 5. Anti-Leakage Discipline

1. The prediction service receives only `(customer_id, request_fr)` — never `rfq_id`, `split`, or labels.
2. Every scoring run asserts exact 100% `rfq_id` coverage (no missing or duplicate IDs), including technical errors.
3. Configuration selection order on `dev`: **fewest wrong drafts -> most correct drafts -> most exact matches -> simpler and lower cost**.
4. If `test` errors are ever inspected and fixed after S32, the original report is preserved and any subsequent run is labeled a regression check.
