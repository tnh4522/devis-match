# Data Contract

This document specifies data sources, ground-truth isolation boundaries, split CSV formats, and the PostgreSQL schema for DevisMatch.

## 1. Data Isolation Boundary

```text
data-prep/DevisMatch-Data-Kit.xlsx   (prep script only; never mounted into API)
        |
        v  scripts/prepare_data.py
├── data/catalog/                    (MOUNT :ro into API / ingester)
│   ├── customers.csv                (2 customers, stable IDs)
│   ├── catalog.csv                  (120 SKUs, exact 2-decimal EUR box prices)
│   ├── aliases.csv                  (12 customer-specific alias mappings)
│   └── manifest.json                (SHA-256 & row counts for the 3 catalog CSVs only)
├── data/rfq/                        (evaluation runner only)
│   ├── rfq_dev.csv                  (40 rows DM-001..DM-040)
│   └── rfq_test.csv                 (20 rows DM-041..DM-060 — sealed until S32)
└── evaluation/ground_truth/         (independent scorer only; never mounted into API)
    ├── expected_dev.csv             (40 dev reference answers)
    └── expected_test.csv            (20 test reference answers — blind holdout)
```

- `backend/app/` **never** reads `DevisMatch-Data-Kit.xlsx`, `evaluation/ground_truth/`, or `Expected`.
- `docker-compose.yml` mounts only `./data/catalog:/data/catalog:ro`.
- `backend/tests/test_isolation.py` statically verifies runtime code and `evaluation/run_eval.py` against leakage tokens.

## 2. Catalog CSV Contracts (`data/catalog/`)

All CSV files are `UTF-8` (no BOM), `LF` line endings, comma-delimited.

### `customers.csv`
| Column | Type | Required | Rule |
|---|---|---|---|
| `customer_id` | string | Yes | Stable slug key `cust_<slug>`, unique. |
| `display_name` | string | Yes | Unique display name (e.g. `Atelier Nord`). |

### `catalog.csv`
| Column | Type | Required | Rule |
|---|---|---|---|
| `sku` | string | Yes | Unique per catalog version. |
| `name_fr` | string | Yes | Non-empty French product designation. |
| `head` | enum | Yes | One of `CHC`, `TH`, `FHC`. |
| `thread_mm` | int | Yes | `> 0`. |
| `length_mm` | int | Yes | `> 0`. |
| `grade` | enum | Yes | One of `A2`, `A4`. |
| `pack_qty` | int | Yes | `> 0` (pieces per whole box). |
| `price_eur_box` | decimal string | Yes | `> 0`, representable in **exact cents** (max 2 decimal places, e.g. `8.80`, `12.00`). Blank, zero, negative, or sub-cent values (`12.345`) abort the entire batch. |

- Uniqueness per version: no two SKUs may share `(head, thread_mm, length_mm, grade)`.
- Excel XML IEEE-754 note: 13 numeric cells in `DevisMatch-Data-Kit.xlsx` contain IEEE-754 tails (e.g. `8.800000000000001`). `scripts/prepare_data.py` uses `Decimal(str(float_value))` and checks exact divisibility by `0.01`, eliminating binary float noise while still rejecting genuine sub-cent values like `12.345`.

### `aliases.csv`
| Column | Type | Required | Rule |
|---|---|---|---|
| `customer_id` | string | Yes | Must exist in `customers.csv`. |
| `customer` | string | Yes | Must match `display_name` for `customer_id`. |
| `client_ref` | string | Yes | Stored verbatim in `raw_ref`. |
| `sku` | string | Yes | Must exist in `catalog.csv` of the **same version**. |

- `normalized_ref` normalization: Unicode `NFKC` + `NFKD` accent stripping, trim, uppercase, strip spaces, underscores, and dash variants (`-`, `–`, `—`, `−`, `_`). Example: `V-17`, `v 17`, `V17` -> `V17`.
- Unique per `(catalog_version_id, customer_id, normalized_ref)`. Different customers may reuse the same reference pointing to different SKUs.

## 3. `source_hash` and Idempotency

`python -m app.catalog.ingest` hashes canonical JSON of the sorted catalog rows (order- and line-ending-independent):
- Matching the currently active `source_hash` -> `SKIPPED_NOOP` (zero rows added to `catalog_versions`, `customers`, `products`, `customer_aliases`).
- Matching an older inactive `source_hash` -> atomically reactivates that version (`REACTIVATED`) without duplicating rows.
- New `source_hash` -> inserts new customers, an inactive `catalog_versions` row, all `products`, and all `customer_aliases`, then swaps `is_active` inside a **single atomic transaction**.
- Any validation or DB constraint failure rolls back the entire transaction and records a `FAILED` row in the append-only `catalog_import_runs` audit table in a separate transaction.

## 4. Database Schema (Alembic Migrations)

### Migration `0001_initial_catalog_schema` (Week 1)
- `catalog_versions`: `UNIQUE(version_code)`, `UNIQUE(source_hash)`, partial unique index enforcing at most one row with `is_active = true`.
- `catalog_import_runs`: append-only audit log (`SUCCEEDED`, `SKIPPED_NOOP`, `REACTIVATED`, `FAILED`).
- `customers`: `id` PK, `UNIQUE(display_name)`.
- `products`: `UNIQUE(catalog_version_id, sku)`, `UNIQUE(catalog_version_id, head, thread_mm, length_mm, grade)`, `CHECK` constraints for enums, positive integers, and `currency = 'EUR'`.
- `customer_aliases`: `UNIQUE(catalog_version_id, customer_id, normalized_ref)`, composite FK `(catalog_version_id, sku) -> products(catalog_version_id, sku)`.

### Migration `0002_rfq_and_match_tables` (Week 2)
- `rfqs`: FK `customer_id`, FK `catalog_version_id`, `source` (`text`/`xlsx`/`api`), `raw_text`, `notes`, `version >= 1`.
- `rfq_lines`: `UNIQUE(rfq_id, line_no)`, `request_fr` (verbatim).
- `match_runs`: `config_name`, `config_version`, `is_initial` (preserves first pre-review run).
- `line_decisions`: `UNIQUE(match_run_id, rfq_line_id)`, `route`, `reason_code`, pricing/quantity columns, and `JSONB` (PostgreSQL) / `JSON` (SQLite) evidence, candidates, conflicts, and missing fields.

### Migration `0003_ai_telemetry_and_ranking` (Week 3)
- `match_runs`: adds `ai_mode`, `model_name`, `prompt_version`, `ai_calls_count`, `ai_real_calls_count`, `ai_errors_count`, `ai_input_tokens`, `ai_output_tokens`, `ai_total_tokens`, `ai_estimated_cost_usd`.
- `line_decisions`: adds `rejected_candidates_json`, `ai_suggestions_json`, `ai_trace_json`.

### Migration `0004_reviews_consents_and_quotes` (Week 4)
- `rfq_lines`: adds `version >= 1`, `overrides_json`, and `effective_decision_id` FK -> `line_decisions.id`.
- `quotes`: immutable quote snapshots (`UNIQUE(rfq_id, version)`, `quote_number`, `rfq_version`, snapshotted customer/catalog version, `status` in `PENDING_APPROVAL`/`APPROVED`/`SUPERSEDED`/`REJECTED`, totals in integer cents, `created_by`, `approved_by`, `approved_at`, internal `notes`).
- `quote_lines`: `UNIQUE(quote_id, line_no)`, `rfq_line_id`, `source_decision_id`, snapshotted `sku`, `name_fr`, `client_ref`, `requested_qty`, `pack_qty`, `boxes`, `delivered_qty`, `price_cents_box`, `total_cents`, `pack_consent_event_id`. Never merges source lines with the same SKU.
- `review_events`: strictly append-only audit log for line reviews, manual SKU overrides, pack consents (`ACCEPTED`/`REJECTED`/`INVALIDATED`), and quote lifecycle transitions (`QUOTE_CREATED`, `QUOTE_APPROVED`, `QUOTE_SUPERSEDED`).

### Migration `0005_erp_exports` (Week 5)
- `erp_exports`: idempotent outbound ERP draft-quote ledger (`UNIQUE(target, idempotency_key)`, partial unique index on `(target, quote_id)` where `status IN ('PENDING', 'SUCCEEDED', 'UNKNOWN')`, `target` in `mock_erp`/`odoo`, SHA-256 `payload_hash`, canonical `payload_json`, `status`, `remote_id`, `remote_state`, `remote_snapshot_json`, `reconciled_at`, `error_code`, `error_message`, `created_by`, timestamps).
- `mock_erp_records`: local simulated remote ERP draft store (`UNIQUE(remote_id)`, `UNIQUE(idempotency_key)`, `currency = 'EUR'`, `state = 'draft'`, `total_cents > 0`, `payload_json`). Used strictly when `ERP_MODE=mock` so lost-response outcomes persist across requests and restarts for reconciliation.

## 5. PostgreSQL vs SQLite Testing Note

- **Primary target (Docker Compose & CI):** PostgreSQL 16 (`psycopg` v3).
- **Local fallback:** SQLite automatically enables `PRAGMA foreign_keys=ON` on every connection so composite FKs, `UNIQUE`, `CHECK`, and partial unique indexes are enforced identically. Acceptance evidence always records the exact database dialect and engine version.
