# API Contract (Weeks 1–6)

All JSON endpoints return `application/json` encoded as `UTF-8`. Monetary values are exact **integer cents in EUR excluding tax (HT)**. External integrations default to offline/mocked (`DEFAULT_MATCH_CONFIG=config_b`, `AI_MODE=off`, `ERP_MODE=mock`).

## Demo Role Headers

Mutating review, consent, quote creation, approval, and export endpoints read demo identity headers enforced strictly on the backend:

- `X-Actor-Id`: actor identifier (e.g. `alice.sales`, `bob.approver`). Defaults to `sales.demo` on sales-only endpoints if omitted; required on approval.
- `X-Actor-Role`: `sales` or `approver`. Defaults to `sales` on sales-only endpoints; **never** defaults to `approver`.
- Approval (`POST /quotes/{quote_id}/approve`) requires `X-Actor-Role: approver` **and** `X-Actor-Id != quote.created_by` (separation of duties; HTTP `403 Forbidden` otherwise).

---

## 1. System & Catalog

### `GET /health`
- `200 OK`: `{"status": "ok", "database": "ok", "erp_mode": "mock", "ai_mode": "off"}`
- `503 Service Unavailable`: `{"status": "degraded", "database": "error", ...}` (never leaks credentials).

### `GET /customers`
- `200 OK`: list of `{"id": "cust_atelier_nord", "display_name": "Atelier Nord"}`.

### `GET /products`
- Optional query: `q` (case-insensitive substring match against `sku` or `name_fr`).
- `200 OK`: active-catalog SKU list (`sku`, `name_fr`, `head`, `thread_mm`, `length_mm`, `grade`, `pack_qty`, `price_cents_box`, `currency`).

---

## 2. RFQ Intake & Analysis

### `GET /rfqs`
- Optional query: `limit` (1–100, default 50).
- `200 OK`: recent RFQs ordered newest-first with line counts, `blocked_lines_count`, `ready_for_quote`, `can_export`, and `latest_quote_status`.

### `GET /rfqs/xlsx-template`
- `200 OK`: downloads a two-column `.xlsx` template (`line_no`, `request_fr`) with two synthetic sample rows.

### `POST /rfqs/import-xlsx`
Upload an `.xlsx` RFQ workbook via `multipart/form-data` (`customer_id`, optional `notes`, optional `dry_run` boolean default `false`, `file`).

- **Guardrails:** max **1 MB**, max **50 rows**, exact row-1 headers `line_no` and `request_fr`, rejects Excel formulas and formula-like leading characters (`=`, `+`, `-`, `@`, `\t`, `\r`), rejects duplicate/non-positive/non-integer `line_no` and empty product rows. Preserves original `line_no` values.
- **Responses:** `200 OK` (`XlsxPreviewResponse` when `dry_run=true`), `201 Created` (`RfqDetailResponse` with `source="xlsx"`), `404` (unknown customer), `422` (`code: "XLSX_VALIDATION_ERROR"` with exact `errors[]` containing `row`, `column`, `message`).

### `POST /rfqs`
Create an RFQ scoped to a **single customer** and the currently active catalog version.

- **Body:** Supply **exactly one** of `raw_text` (split on newlines, skipping blank lines, never dropping difficult lines) or `lines` (array of non-empty strings). Max **50 lines**. Optional `source` (`text` | `xlsx` | `api`) and internal `notes`.
- **Responses:** `201 Created` (`RfqDetailResponse`), `404` (unknown customer), `422` (invalid/empty/>50 lines), `503` (no active catalog).

### `POST /rfqs/{rfq_id}/analyze`
Run matching across all lines of the RFQ, persisting a `match_runs` row (`is_initial = true` on the first run) and `line_decisions`, and updating each line's `effective_decision_id`.

- **Optional body / query:** `{"config_name": "baseline_a" | "config_b" | "config_c", "refresh_catalog": false}`.
  - Defaults to `DEFAULT_MATCH_CONFIG` (`config_b`).
  - When `refresh_catalog: true`, updates the RFQ to the currently active catalog version (and invalidates any stale pack consents whose price/pack changed).
- **Responses:** `200 OK` (`MatchRunResponse`), `404`, `422` (zero or negative quantity detected, with `errors[]` containing `line_no`, `raw_value`, `source_text`, `start`, `end`, `reason`).

### `GET /rfqs/{rfq_id}`
Returns the RFQ header, `version`, `lines` (each with verbatim `request_fr`, `version`, `overrides`, `consent_status`, `consented_qty`, `effective_decision`), `latest_run`, `ready_for_quote`, `can_export`, and `quotes` summary list.

### `GET /rfqs/{rfq_id}/events`
Returns the strictly append-only audit trail (`review_events`) ordered chronologically.

---

## 3. Exception Review & Pack Consent (Week 4)

### `POST /lines/{line_id}/reviews` *(Role: `sales`)*
Record a sourced attribute override or manual SKU selection on an RFQ line. Preserves verbatim `request_fr`, original requested quantity, and the initial `MatchRun` (`is_initial=true`). Does **not** modify `customer_aliases`.

- **Body:**
```json
{
  "expected_version": 1,
  "reason": "Customer confirmed stainless grade A4 by email.",
  "overrides": {"grade": "A4"},
  "forced_sku": null,
  "config_name": "config_b"
}
```
- **Responses:**
  - `200 OK`: updated `RfqDetailResponse` (`rfq.version` and `line.version` incremented by 1; any prior `PENDING_APPROVAL` quote marked `SUPERSEDED`; prior pack consent invalidated if SKU/qty/price/route changed).
  - `403` (wrong role), `404` (line not found), `409` (stale `expected_version`), `422` (missing reason, invalid override, unknown `forced_sku`, or non-positive quantity).

### `POST /lines/{line_id}/pack-consents` *(Role: `sales`)*
Record customer acceptance or rejection of a whole-box rounding proposal for a `PACK_REVIEW` line.

- **Body:**
```json
{
  "expected_version": 1,
  "accepted": true,
  "consented_qty": 300,
  "consent_source": "Customer email 2026-12-16 14:20",
  "reason": "Customer agreed to 3 boxes of 100 (300 pcs, 36.00 EUR HT)."
}
```
- If `accepted: true`, `consented_qty` must equal `effective_decision.proposed`, `consent_source` must be non-empty, and the line's price/pack must still match the current active catalog.
- If `accepted: false`, the line remains blocked (`REJECTED`), `rfq.version` increments, and any `PENDING_APPROVAL` quote is superseded.
- **Responses:** `200 OK` (`RfqDetailResponse`), `403`, `404`, `409` (stale `expected_version`, line is not `PACK_REVIEW`, or `CATALOG_PRICE_CHANGED`), `422` (qty mismatch or blank source/reason).

---

## 4. Quote Snapshots, Approval & Excel Export (Week 4)

### `POST /rfqs/{rfq_id}/quotes` *(Role: `sales`)*
Create an immutable quote snapshot (`PENDING_APPROVAL`) when **every** line is `DRAFT` or `PACK_REVIEW` with a valid accepted consent and matches the current active catalog price/pack. Preserves each source line separately (never merges duplicate SKUs).

- **Body:** `{"expected_version": 2, "notes": "Internal note — never exported"}`
- **Responses:** `201 Created` (`QuoteDetailResponse`), `403`, `404`, `409` (stale `expected_version`, blocked lines with `blocked_lines[]`, or `CATALOG_PRICE_CHANGED`).

### `GET /quotes/{quote_id}`
Return full snapshotted quote details, including `lines`, `status`, `rfq_version`, `created_by`, `approved_by`, `catalog_drift` (list of any price/pack differences vs active catalog), and `can_export`.

### `POST /quotes/{quote_id}/approve` *(Role: `approver`, `X-Actor-Id != created_by`)*
Atomically approve a `PENDING_APPROVAL` quote snapshot.

- **Body:** `{"expected_version": 2, "reason": "Verified pricing and customer pack consent."}`
- **Responses:** `200 OK` (`QuoteDetailResponse`), `403` (not approver or self-approval), `404`, `409` (stale `expected_version`, RFQ modified after snapshot, quote not `PENDING_APPROVAL`, or `CATALOG_PRICE_CHANGED`).

### `GET /quotes/{quote_id}/xlsx` *(Role: `sales` or `approver`)*
Download the French quote spreadsheet (`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, sheet `Devis`).

- **Export guards (HTTP `409 Conflict` if violated):** quote must be `APPROVED`, `rfq.version == quote.rfq_version`, and every line must still match the current active catalog's SKU, `pack_qty`, and `price_cents_box`.
- **Columns:** `Référence`, `Désignation`, `Conditionnement`, `Nb de boîtes`, `Quantité livrée`, `Prix HT / boîte`, `Total HT` (exact EUR amounts, plus totals row).
- **Security:** All text cells starting with `=`, `+`, `-`, `@`, `\t`, or `\r` are escaped with a leading `'` and forced to string type (`data_type = "s"`). Internal notes, cost prices, audit reasons, and AI scores/suggestions are never included.

---

## 5. ERP Draft Export & Reconciliation (Weeks 5–6)

Default ERP mode uses a database-backed **mock adapter** (`ERP_MODE=mock`). An optional **Odoo 19 External JSON-2 adapter** (`ERP_MODE=odoo`, `POST /json/2/<model>/<method>` with `Authorization: bearer <ODOO_API_KEY>` and `X-Odoo-Database: <ODOO_DB>`) implements the exact same contract and creates **draft quotations only** (`state = "draft"`) in a single atomic `sale.order/create` call with inline `order_line` commands. Standard Odoo 19 `sale.order.client_order_ref` does not enforce a server-side `UNIQUE` constraint without a custom module; duplicate protection relies on DevisMatch's local `erp_exports` unique constraints plus `POST /erp-exports/{export_id}/reconcile`. Every exported line is sent strictly in **box** units (`quantity = boxes`, `uom = "box"`, `unit_price_cents_box`) — never raw pieces against a per-box price — and verified by read-back before marking `SUCCEEDED`.

### `GET /quotes/{quote_id}/erp-exports` *(Role: `sales` or `approver`)*
Returns all persisted `erp_exports` ledger rows for the quote, newest first.

### `POST /quotes/{quote_id}/erp-exports` *(Role: `sales` or `approver`)*
Create or idempotently replay an ERP draft-quote export for an exportable (`APPROVED`, current RFQ version, zero catalog drift) quote.

- **Optional body:**
```json
{
  "idempotency_key": "quote-DM-Q-00001-V1",
  "external_reference": "DM-Q-00001-V1",
  "simulate": "success"
}
```
  - `simulate` is permitted **only** when `ERP_MODE=mock` (`success`, `reject`, `lost_response`, `lost_before_write`, `unit_piece_only`).
- **Responses:**
  - `201 Created`: newly created and read-back-verified draft (`status: "SUCCEEDED"`, `remote_id`, `replayed: false`).
  - `200 OK`: idempotent replay of an existing `SUCCEEDED` export with identical `idempotency_key` and `payload_hash` (`replayed: true`, same `remote_id`).
  - `409 Conflict`: unapproved/drifted quote, `IDEMPOTENCY_PAYLOAD_MISMATCH` (same key, different payload hash), `QUOTE_ALREADY_EXPORTED`, `ERP_EXPORT_IN_PROGRESS`, `ERP_EXPORT_RECONCILE_REQUIRED` (`UNKNOWN`), or `ERP_EXPORT_KEY_FAILED`.
  - `422 Unprocessable Content`: `ERP_UOM_MISMATCH` (piece-only ERP product rejected before write) or invalid `simulate` option.
  - `502 Bad Gateway`: deterministic remote rejection (`FAILED`) or read-back mismatch (`ERP_READBACK_MISMATCH`).
  - `503 Service Unavailable`: `ERP_MODE=odoo` selected without sandbox configuration.
  - `504 Gateway Timeout`: uncertain outcome (`UNKNOWN`, e.g. `lost_response` after remote write); call `POST /erp-exports/{export_id}/reconcile` before retrying.

### `POST /erp-exports/{export_id}/reconcile` *(Role: `sales` or `approver`)*
Queries the remote ERP adapter by `idempotency_key` for an `UNKNOWN` export:
- Remote draft found & read-back matches -> marks `SUCCEEDED` and returns `200 OK` (zero duplicates created).
- Remote draft not found -> marks `FAILED` (`REMOTE_NOT_FOUND_ON_RECONCILE`) and returns `200 OK` (safe to retry with a new key).
- Remote draft mismatched -> marks `FAILED` (`ERP_READBACK_MISMATCH`) and returns `409 Conflict`.
