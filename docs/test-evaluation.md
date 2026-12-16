# Final Blind Test Evaluation & Deviation Analysis (S32–S33)

> **Scope & integrity disclosure:** All 60 RFQs (40 `dev`, 20 `test`), 120 SKUs, 12 customer aliases, and 2 customers are **100% synthetic**. The `test` split (`DM-041`..`DM-060`) remained sealed until session `S32`, was executed **once** via `evaluation/run_eval.py --split test --allow-test` against the clean frozen commit `74a0ae5` (`dirty: False`), and its raw predictions (`evaluation/runs/locked-config-b-test.jsonl`) were saved verbatim before scoring.

---

## 1. Unified Comparison Table (`dev` + Blind `test`)

| Config | Split | Wrong drafts | Correct / eligible drafts | Exact row match (5 fields) | Top-1 SKU | Recall@5 | Real AI calls | p95 (ms) | Est. API cost |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `baseline_a` (`2.0.0`) | `dev` (40) | **0** | 16/16 | 40/40 | 24/24 | 24/24 | 0 | 77.8 *(ASGI)* | `$0` |
| `config_b` (`3.0.0`) | `dev` (40) | **0** | 16/16 | 40/40 | 24/24 | 24/24 | 0 | 80.0 *(ASGI)* | `$0` |
| `config_c` (`3.0.0`, mock) | `dev` (40) | **0** | 16/16 | 40/40 | 24/24 | 24/24 | 0 | 167.9 *(ASGI)* | — *(mock)* |
| `config_c` (`3.0.0`, live Gemini) | `dev` (40) | **0** | 16/16 | 40/40 | 24/24 | 24/24 | 0 | 151.3 *(ASGI)* | `$0.00` |
| **Locked `config_b` (`3.0.0`)** | **`test` (20)** | **0** | **7/7** | **20/20** | **12/12** | **12/12** | **0** | **178.4 *(HTTP)*** | **`$0`** |

*Note on latency transport:* Week 3 A/B/C runs used `asgi_inprocess` against PostgreSQL 16 (p50 `50.8`–`74.1` ms). The S32 blind `test` run executed over live Docker HTTP (`http://localhost:8000`, `POST /rfqs` + `POST /rfqs/{id}/analyze` per row), recording `p50 = 137.485 ms` and `p95 = 178.428 ms`.

---

## 2. Detailed Blind `test` Metrics (`DM-041`..`DM-060`)

- **Frozen commit:** `74a0ae5` (`dirty: False`) · **Catalog:** `v1` (`source_workbook_sha256`: `a784c449082ea7945873f44fa086e06d0913b311f189ea53bb2b2ebd27729124`)
- **ID coverage:** `20/20` unique IDs (`0` missing, `0` duplicate, `0` HTTP/technical errors)
- **Raw predictions:** [locked-config-b-test.jsonl](../evaluation/runs/locked-config-b-test.jsonl) · [metadata](../evaluation/runs/locked-config-b-test.meta.json)
- **Independent scorer output:** [locked-config-b-test-report.md](../evaluation/reports/locked-config-b-test-report.md) · [Excel paste CSV](../evaluation/reports/locked-config-b-test-excel.csv)

| Metric | Measured | Target / Reference |
|---|---:|---|
| **Wrong drafts** | **`0`** | `0` (mandatory release gate) |
| Draft precision | `7/7` (`100.0%`) | `100%` (no wrong drafts) |
| Draft recall (eligible) | `7/7` (`100.0%`) | `>= 6/7` (`85.7%`) |
| Draft rate | `7/20` (`35.0%`) | Ceiling `7/20` when 0 wrong drafts |
| Exact row match (all 5 graded fields) | `20/20` (`100.0%`) | Includes all 13 non-draft stop rows |
| Top-1 SKU accuracy | `12/12` (`100.0%`) | Denominator: 12 ground-truth priced rows |
| Recall@5 | `12/12` (`100.0%`) | Denominator: 12 ground-truth priced rows |
| Standalone arithmetic check | `12/12` (`100.0%`) | Verified `pack_qty`, `boxes`, `proposed`, `total_cents`, `route` directly against `catalog.csv` |

### Route Distribution (`test`)

| Route | Expected | Predicted | Delta |
|---|---:|---:|---:|
| `DRAFT` | 7 | 7 | 0 |
| `PACK_REVIEW` | 5 | 5 | 0 |
| `CLARIFY` | 3 | 3 | 0 |
| `CONFLICT` | 3 | 3 | 0 |
| `NO_MATCH` | 2 | 2 | 0 |
| **Total** | **20** | **20** | **0** |

---

## 3. Deviation Breakdown by Failure Category

| Category | Blind `test` errors (n=20) | Known residual risks (from `challenge` n=12 & manual probes) |
|---|---:|---|
| Extraction (French parsing, dimensions, grades) | `0` | On `challenge`, typos (`cylindriqe`, `CH-001`), unapproved trade abbreviations (`BTR`, `CH-002`), and reordered phrasing (`CH-003`) stay safely in `CLARIFY` under `config_b` (`0` wrong drafts). Enabling opt-in `config_c` (live Gemini) resolved `CH-003` (`12/12` on `challenge`) while still holding `CH-001` and `CH-002` in `CLARIFY`. |
| Matching & customer alias scoping | `0` | `BTR` has zero lexical overlap with `tête cylindrique à six pans creux`, so RapidFuzz ranks `TH` (`48.1`) above `CHC` (`42.92`) on `CH-002`. Fixable via an explicitly approved synonym entry, never by loosening hard attribute filters. |
| Unit conversion & box rounding | `0` | `20/20` exact on `test` and `12/12` standalone arithmetic; `0` silent quantity inflation. |
| Pricing & catalog versioning | `0` | Integer-cent EUR math; post-approval catalog price drift blocks both Excel and ERP export (`409 CATALOG_PRICE_CHANGED`). |
| External services (AI / ERP) | `0` | `config_b` runs with `AI_MODE=off` (`0` external calls). ERP integration defaults to `mock`; optional Odoo 19 JSON-2 adapter verified on a local Docker `odoo:19` Community sandbox (`Q18`). Standard Odoo `client_order_ref` lacks a server-side `UNIQUE` constraint without a custom addon. |

---

## 4. Important Statistical Caveats

- **Small sample size (`n = 20`):** A `20/20` score on 20 rows carries a wide confidence interval and **does not** prove equivalent accuracy on noisy production inbox traffic.
- **Synthetic templates:** The synthetic dataset uses relatively regular French phrasing across `dev` and `test`. Real-world distributors encounter abbreviations (`BTR`, `H`, `FHC/90`), typos, ambiguous attachments, multi-unit lines, and implicit contract terms.
- **Next step before production rollout:** Collect anonymized real customer RFQs with permission, label them with a domain specialist, and split a fresh holdout set by **customer**, **phrasing template**, and **time** before enabling auto-draft routing on live quotes.

## 5. Release Gate Verdict

Locked `config_b` (`3.0.0`, `AI_MODE=off`, `ERP_MODE=mock`) **meets all S32 release criteria** (`0` wrong drafts, `7/7 >= 6/7` eligible drafts, `20/20` exact match, `12/12` standalone arithmetic, `0` technical errors). No code modifications were made to the matching engine after viewing `test` results; this report remains the single primary blind-holdout result.
