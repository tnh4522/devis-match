# Decision Policy and Export Blocking Rules (S01)

## 1. Per-Line Decision Priority

1. **Technical input validation:** `requested <= 0`, negative quantities, or malformed types fail validation (HTTP `422`) rather than being labeled `NO_MATCH`.
2. **Customer-specific alias lookup (`client_ref`):**
   - Normalize `client_ref` (Unicode `NFKC`/`NFKD` accent strip, uppercase, remove spaces, underscores, and dash variants).
   - Query strictly by `(catalog_version_id, customer_id, normalized_ref)`.
   - If `client_ref` is present and **unmapped** for this customer -> stop immediately with **`NO_MATCH`** (`UNKNOWN_CLIENT_REF`).
   - If mapped -> compare **every** explicitly stated attribute (`head`, `thread_mm`, `length_mm`, `grade`) against the mapped SKU. Any mismatch -> **`CONFLICT`** (`ALIAS_SPEC_CONFLICT`).
3. **Catalog filtering (when no `client_ref` is present):**
   - Filter active catalog `products` by all verified attributes.
   - `0` matches -> **`NO_MATCH`** (`NO_CATALOG_MATCH`), returning up to 3 closest rejected SKUs with exact exclusion reasons.
   - `>= 2` matches -> **`CLARIFY`** (`MISSING_GRADE`, `MISSING_LENGTH`, `MISSING_THREAD`, `MISSING_HEAD`, or `AMBIGUOUS_CANDIDATES`). In `config_b`/`config_c`, RapidFuzz ranks at most 5 *eligible* candidates without ever changing the route.
   - `1` match -> verify positive quantity and consistent box units.
4. **Whole-box calculation (only after 1 unique SKU and a positive integer `requested` are verified):**
   - `extra = proposed - requested == 0` -> **`DRAFT`**.
   - `extra > 0` -> **`PACK_REVIEW`**.

> **AI & ranking guardrail:** Unverified AI suggestions and text-similarity scores may never fill missing attributes silently, relax hard dimension/grade/alias filters, or promote a rejected/ambiguous candidate into `DRAFT`.

## 2. Five Standard Routes

| Route | Condition | `sku` | Box & price fields | `requested` | `can_export` |
|---|---|---|---|---|---|
| `NO_MATCH` | Unmapped client ref or 0 matching SKUs | `null` | `null` | Kept if parsed | `false` |
| `CONFLICT` | Known alias contradicted by >= 1 stated attribute | `null` | `null` | Kept if parsed | `false` |
| `CLARIFY` | >= 2 candidates, missing spec/qty, or unit/pack conflict | `null` | `null` | Kept if parsed | `false` |
| `PACK_REVIEW` | 1 SKU, partial box (`extra > 0`) | Set | Set (proposed) | Preserved verbatim | `false` (needs consent + approval) |
| `DRAFT` | 1 SKU, exact whole boxes (`extra == 0`) | Set | Set | Preserved verbatim | `false` (needs approval) |

## 3. Fail-Closed Pricing

- For `NO_MATCH`, `CONFLICT`, `CLARIFY`, and technical errors: `sku`, `pack_qty`, `boxes`, `proposed`, `extra`, `price_cents_box`, and `total_cents` **must be `null`** (never `0`).
- Candidate SKUs appear only in internal review fields (`candidates`, `rejected_candidates`), never in official pricing fields.
- All monetary arithmetic uses exact integer cents (`int`); floating-point inputs are rejected at runtime.

## 4. Quote-Level Blocking Rules

In the MVP, **a single unresolved line blocks the entire quote** (both Excel export and ERP export).

1. **Creating a quote snapshot (`POST /rfqs/{id}/quotes`):**
   - RFQ has at least 1 line.
   - Every line is either `DRAFT` or `PACK_REVIEW` with a **valid** accepted pack consent bound to `line.version`, `customer_id`, `sku`, `proposed`, `price_cents_box`, `total_cents`, and active catalog pack/price.
   - Every line matches the **current active catalog** `pack_qty` and `price_cents_box` (otherwise HTTP `409 Conflict` with `CATALOG_PRICE_CHANGED`).
2. **Approving a quote (`POST /quotes/{id}/approve`):**
   - Caller must hold role `approver` and **cannot** be the same actor who created the quote (HTTP `403 Forbidden`).
   - `expected_version` must match `quote.rfq_version` and current `rfq.version` (otherwise HTTP `409 Conflict`).
   - Quote status must be `PENDING_APPROVAL` and snapshotted prices must still match the current active catalog (otherwise HTTP `409 Conflict`).
3. **Exporting Excel / ERP (`GET /quotes/{id}/xlsx`):**
   - Quote status must be `APPROVED` (otherwise HTTP `409 Conflict`).
   - `rfq.version` must still equal `quote.rfq_version` (any later edit or revoked consent blocks export).
   - Snapshotted prices and pack quantities must still match the current active catalog; if the catalog changed after approval, export is blocked (`409 Conflict`) while preserving the immutable approved snapshot for audit history.
   - All rules are enforced on the **backend**, even for direct API calls.
