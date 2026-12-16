# Case Study — DevisMatch: French RFQ-to-Quote Automation for Industrial Distributors

> Built a French RFQ workflow that maps customer-specific references to ERP products, flags conflicting specifications, and routes full-box quantity changes for approval before quote export.

---

## 1. The Business Problem

Inside sales teams at stainless-steel fastener distributors in France quote incoming email and spreadsheet requests every day. Two buyers frequently write the exact same sentence:

> *"Bonjour, merci de chiffrer 250 vis réf. V-17."*

Yet the correct commercial response is completely different:

| Customer | Customer alias `V-17` | Pack size | Box price (HT) | Calculation | Required route |
|---|---|---:|---:|---|---|
| **Atelier Nord** | `CHC-06-020-A2` | 100 pcs/box | 12.00 EUR | 3 boxes = 300 pcs (`+50` extra) -> 36.00 EUR | **`PACK_REVIEW`** — hold until buyer confirms 300 pcs |
| **Atelier Sud** | `CHC-06-020-A4` | 50 pcs/box | 9.00 EUR | 5 boxes = 250 pcs (`0` extra) -> 45.00 EUR | **`DRAFT`** — ready for internal approval |

A generic LLM or shared fuzzy matcher fails quietly on these workflows: it leaks aliases between customers, rounds quantities silently, substitutes `A2` for `A4` stainless steel, or sends raw piece counts (`300`) against per-box prices (`12 EUR/box`).

---

## 2. Three Costly Failure Modes — and How DevisMatch Stops Them

### Failure 1 — Cross-customer alias leakage & specification conflicts
- **Risk:** Mapping `V-17` globally or trusting an alias when the customer writes *"250 vis réf. V-17 en inox A4"* ships the wrong stainless grade (`A2` instead of `A4`).
- **Control:** Every alias lookup is strictly scoped to `(catalog_version_id, customer_id, normalized_ref)`. After resolving an alias, DevisMatch verifies **every** attribute stated in the French text. Any mismatch fails closed to `CONFLICT` with `sku = null`, `total_cents = null`, an exact diff table (`A4` vs `A2`), and a ready-to-copy French clarification question. Manual one-off SKU overrides require a logged reason and **never** alter shared `customer_aliases`.

### Failure 2 — Silent whole-box rounding & stale approvals
- **Risk:** Quoting 250 pcs at 36 EUR without consent causes delivery disputes; editing a catalog price or line in a second browser tab after approval exposes stale pricing.
- **Control:** Prices are converted to **exact integer cents** (EUR HT) at ingest and rounded up via integer ceiling division (`(requested + pack_qty - 1) // pack_qty`). `requested`, `proposed`, and `consented_qty` stay strictly separate. Any non-zero remainder routes to `PACK_REVIEW` and blocks quote creation until consent is captured in the append-only `review_events` ledger. Changing the line or active catalog price/pack automatically invalidates prior consent, and every mutation enforces optimistic locking (`expected_version` -> HTTP `409`). Approval requires an `approver` role distinct from the quote creator (separation of duties), and any post-approval catalog price drift blocks both Excel and ERP export (`409 CATALOG_PRICE_CHANGED`).

### Failure 3 — Unit-of-measure disasters, formula injection, and duplicate ERP drafts
- **Risk:** Sending `300` pieces with a `12.00 EUR/box` price creates a `3,600 EUR` quotation instead of `36 EUR`; customer text like `=HYPERLINK(...)` executes inside Excel; retrying a timed-out ERP call creates duplicate draft orders.
- **Control:**
  - **Safe XLSX:** Upload validation enforces `<= 1 MB`, `<= 50 rows`, exact headers (`line_no`, `request_fr`), and rejects formulas/formula-like strings with exact row/column errors. Export writes exact `Decimal` EUR totals, preserves duplicate SKUs as separate rows, excludes internal notes, and escapes leading `=`, `+`, `-`, `@`, `\t`, `\r` as literal strings (`data_type = "s"`).
  - **Idempotent ERP export:** Every export sends strictly **box** quantities (`quantity = boxes`, `uom = "box"`, `unit_price_cents_box`) and blocks piece-only ERP products (`422 ERP_UOM_MISMATCH`) before writing. An `erp_exports` ledger enforces unique `(target, idempotency_key)` plus an active partial unique index per `(target, quote_id)`. Replays return the original remote ID (`200`), payload changes with the same key return `409 IDEMPOTENCY_PAYLOAD_MISMATCH`, and lost responses transition to `UNKNOWN` and require `POST /erp-exports/{id}/reconcile` (read-back lookup by key) before retrying.

---

## 3. Architecture

- **Backend:** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic (5 migrations, 14 tables), PostgreSQL 16 (plus SQLite parity for offline tests), `rapidfuzz`, `openpyxl`, `httpx`, optional `google-genai` (Interactions API).
- **Frontend:** React 19 + TypeScript (Vite, Nginx reverse proxy in Docker), 3-screen English workbench (**New Request**, **Line Review**, **Quote & Export**) with inline verbatim evidence highlights and per-tab demo actor switching (`sessionStorage`).
- **Evaluation isolation:** Raw workbook (`data-prep/DevisMatch-Data-Kit.xlsx`) and `evaluation/ground_truth/` are never mounted into Docker containers or read by runtime code (enforced statically by `backend/tests/test_isolation.py`).

---

## 4. Measured Results (Synthetic Benchmark)

- **Configuration selection (`dev`, 40 synthetic RFQs):** `baseline_a`, `config_b` (+RapidFuzz post-filter ranking), `config_c` (mock), and `config_c` (live `gemini-3.5-flash-lite`) all tied at **`0` wrong drafts**, **`16/16` eligible drafts**, and **`40/40` exact row matches**. Because gating triggered `0` real AI calls on `dev`, `config_b` (`AI_MODE=off`) was locked as the zero-cost offline MVP default.
- **Hard-case probe (`challenge`, 12 synthetic RFQs, not used for selection):** `config_b` achieved `0` wrong drafts and `11/12` exact matches (`1/2` drafts); opt-in `config_c` (live Gemini) achieved `0` wrong drafts and `12/12` exact matches (`3` real calls, `~$0.00152` estimated Paid Tier equivalent, `p95 = 3,179.6 ms`), safely holding typo/abbreviation lines (`CH-001`, `CH-002`) in `CLARIFY` with unverified suggestions.
- **One-shot blind holdout (`test`, 20 synthetic RFQs `DM-041`..`DM-060`, locked `config_b`, commit `74a0ae5`, `dirty: False`):**
  - **Wrong drafts:** **`0`** (target: `0`)
  - **Correct / eligible drafts:** **`7/7`** (`100.0%`, draft rate `7/20 = 35.0%`)
  - **Exact row match (all 5 graded fields):** **`20/20`** (`100.0%`)
  - **Top-1 SKU & Recall@5:** **`12/12`** (`100.0%`)
  - **Standalone arithmetic check:** **`12/12`** (`100.0%`)
  - **Live HTTP latency:** `p50 = 137.5 ms`, `p95 = 178.4 ms` (`0` real AI calls, `$0` API cost)

---

## 5. Integration Scope & Honest Limitations

- **Default ERP mode:** `ERP_MODE=mock` (database-backed `mock_erp_records` store) so the full demo, replay, rejection, UoM mismatch, and lost-response reconciliation run 100% offline.
- **Odoo 19 verification (`Q18`, P1):** `OdooErpAdapter` implements Odoo 19's External JSON-2 API (`POST /json/2/<model>/<method>` with Bearer API key) and was verified against a **local Docker `odoo:19` Community sandbox** (`19.0-20261215`, `sale_management`), creating a 2-line `60.00 EUR HT` **draft quotation only** (`state = draft`, `3` + `2` `Box of 100`) and verifying read-back and idempotent replay. It has **not** been tested against a production or Odoo Online SaaS tenant. Standard Odoo 19 `sale.order.client_order_ref` does not enforce a server-side `UNIQUE` constraint without a custom addon; duplicate prevention relies on DevisMatch's local `erp_exports` constraints and reconciliation.
- **Synthetic data & sample size:** `n = 20` is small and shares template structure with `dev`. Production deployment requires anonymized real RFQs, domain-expert labeling, and a fresh holdout split by customer, template, and time.
- **Out of scope for MVP:** PDF/OCR ingestion, inbox auto-sync, live inventory, contract discounts, VAT/shipping, multi-currency, automated email sending, order confirmation, and model fine-tuning.
