# DevisMatch Project Scope (S01)

## 1. Context and Primary Users

- **Primary users:** Inside-sales representatives at an industrial stainless-steel fastener distributor in France, plus a quote approver in the demo workflow.
- **Core problem:** Receive French Request for Quote (RFQ) lines from emails or spreadsheets, resolve customer-specific part references, validate technical specifications, calculate whole-box quantities, and submit a draft quote for approval with traceable evidence for every line.
- **Demo opening question (French domain prompt):**
  > *"Deux clients demandent 250 vis V-17. Pourquoi l'un reçoit-il un devis de 45 € et l'autre une demande de confirmation ?"*
- **Data nature:** All customer names, SKUs, client references, unit prices, and 60 RFQ lines are **synthetic** data created for development, testing, and portfolio demonstration.
- **Language convention:** All repository code, documentation, logs, tests, evaluation reports, and acceptance evidence are written in **English**. French is retained strictly for the domain data (`request_fr`, `name_fr`), customer-facing clarification questions (`clarification_question_fr`), and the exported French quote spreadsheet columns.

## 2. MVP Scope and Boundaries

### In Scope (MVP)
- Select **one customer** per RFQ from a controlled list (never guess the customer from free text).
- Accept French RFQs via two channels: pasted line-by-line text or XLSX upload using a dedicated template (`line_no`, `request_fr`, up to 1 MB and 50 lines in the demo).
- Match SKUs via a deterministic rule engine (verified customer-specific alias first, then hard attribute filtering) with verbatim source-span evidence.
- Handle exceptions via 5 standard routes, record customer whole-box quantity consents, keep an append-only audit trail (`review_events`), and enforce optimistic locking (`expected_version`, returning HTTP `409 Conflict` on stale writes).
- Export a French Excel quote (only for the approved version, protected against formula injection, excluding internal notes, cost prices, and AI scores).
- Integrate with ERP via a shared contract, defaulting to `ERP_MODE=mock` with idempotency keys and post-failure reconciliation.
- All prices are quoted **per whole box**, in **EUR excluding tax (HT)**, stored internally as **exact integer cents** (`price_cents_box`).

### Conditional Experiments (Independently Toggleable)
- Live **Gemini API** calls on synthetic data (Structured Outputs via Interactions API) to extract hard-to-parse fields — disabled by default (`AI_MODE=off`); the model never decides the customer, SKU, price, or approval.
- **Odoo 19** integration against a test sandbox via External JSON-2 — only run if a test database with valid API permissions is provisioned.
- Embedding search — evaluated only if `dev` error analysis reveals synonym misses (skipped in S17).

### Out of Scope (Post-MVP)
- Scanned PDFs, OCR, automated mailbox ingestion.
- Live stock checks, contract/date-effective discounts, VAT, shipping, multi-currency.
- Sending emails to customers, confirming Sales Orders, custom model training.
- Distributed task queues (deferred until measured demand).

## 3. Field Groups from `DevisMatch-Data-Kit.xlsx`

### A. Customer Fields
| Source field | Target column | Type & rule |
|---|---|---|
| `customer` (Aliases, RFQ) | `customers.display_name` | Unique display string. Never used as a long-term foreign key. |
| *(generated deterministically)* | `customers.id` | Stable slug primary key (`cust_atelier_nord`, `cust_atelier_sud`). |
| `client_ref` (Aliases) | `customer_aliases.raw_ref` / `normalized_ref` | Valid only for the **exact customer** and **exact catalog version**. Dataset contains 2 customers x 6 overlapping codes (`V-17`, `B-04`, `K-12`, `D-21`, `R-08`, `S-34`) = 12 mappings. |

### B. Product / Catalog Fields
Total: **120 SKUs** = 3 head types x 4 thread diameters x 5 lengths x 2 stainless grades (1 unique configuration <-> 1 SKU per catalog version).

| Source field | Target column | Valid domain |
|---|---|---|
| `sku` | `products.sku` | Unique within a catalog version, e.g. `CHC-06-020-A2`. |
| `name_fr` | `products.name_fr` | Canonical French product designation. |
| `head` | `products.head` | `CHC`, `TH`, `FHC`. |
| `thread_mm` | `products.thread_mm` | Positive integer (`4`, `5`, `6`, `8`). |
| `length_mm` | `products.length_mm` | Positive integer (`12`, `16`, `20`, `25`, `30`). |
| `grade` | `products.grade` | `A2`, `A4`. Never default to `A2` when the line only says `"inox"`. |

### C. Quantity and Packaging Fields
| Field | Source / role | Rule |
|---|---|---|
| `pack_qty` | `Catalog` | Pieces per whole box (`> 0`). Synthetic dataset uses `50` or `100`. |
| `requested` | Extracted from `request_fr` | Requested piece count (positive integer). **Never overwritten** on rounding. |
| `boxes` | Computed | Minimum whole boxes covering `requested`: `ceil(requested / pack_qty)`. |
| `proposed` | Computed | Proposed delivered piece count: `boxes * pack_qty`. |
| `extra` | Computed | Delta: `proposed - requested` (`>= 0`). |
| `consented_qty` | `review_events` | Quantity explicitly accepted by the customer (stored separately from `requested` and `proposed`). |

### D. Pricing and Currency Fields
| Field | Source / role | Rule |
|---|---|---|
| `price_eur_box` | `Catalog` | EUR per whole box (HT) in the source workbook. Raw Excel XML stores IEEE-754 tails on 13 cells (e.g. `8.800000000000001`); the split script normalizes via shortest round-trip decimal (`Decimal(str(float))`) and rejects sub-cent amounts. |
| `price_cents_box` | `products.price_cents_box` | Positive integer in cents (e.g. `12.00 EUR` -> `1200`, `8.80 EUR` -> `880`). |
| `total_cents` | Computed | `boxes * price_cents_box`. `null` whenever no single SKU is selected. |
| `currency` | Fixed | `EUR` (HT — Hors Taxes). |

### E. Workbook Access Boundaries
- **Runtime code (`backend/app/`):** Reads only ingested catalog tables (`customers`, `products`, `customer_aliases`). **Never reads** `Expected`, `Score`, `rfq_test`, or the raw workbook `DevisMatch-Data-Kit.xlsx`.
- **Evaluation runner:** Reads only `RFQ` (`customer_id` and `request_fr`, split into `dev` `DM-001`..`DM-040` and `test` `DM-041`..`DM-060`), keeping `rfq_id` outside the service.
- **Independent scorer:** Reads `Expected` only after the prediction JSONL file is written and frozen.

## 4. First 10 `dev` RFQ Lines (`DM-001` to `DM-010`)

| ID | Customer | Original French text | Key business behavior |
|---|---|---|---|
| `DM-001` | Atelier Nord | `Bonjour, merci de chiffrer 250 vis réf. V-17.` | Nord `V-17` -> `CHC-06-020-A2` (box of 100), partial box -> `PACK_REVIEW`. |
| `DM-002` | Atelier Sud | `Bonjour, merci de chiffrer 250 vis réf. V-17.` | Same text, Sud `V-17` -> `CHC-06-020-A4` (box of 50), exact boxes -> `DRAFT`. |
| `DM-003` | Atelier Nord | `Devis pour 250 vis réf. V-17 en inox A4, svp.` | `V-17` (`A2`) conflicts with `A4` -> `CONFLICT`. |
| `DM-004` | Atelier Sud | `Devis pour 250 vis réf. V-17 en inox A4, svp.` | `V-17` (`A4`) matches `A4` -> `DRAFT`. |
| `DM-005` | Atelier Nord | `Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?` | Missing grade (`A2` or `A4`), 2 candidates -> `CLARIFY`. |
| `DM-006` | Atelier Sud | `Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?` | Same as `DM-005` (no alias) -> `CLARIFY`. |
| `DM-007` | Atelier Nord | `Merci de chiffrer 250 vis CHC M6 × 22 en inox A2.` | Length 22 mm absent from catalog -> `NO_MATCH`. |
| `DM-008` | Atelier Sud | `Merci de chiffrer 250 vis CHC M6 × 22 en inox A2.` | Same as `DM-007` -> `NO_MATCH`. |
| `DM-009` | Atelier Nord | `Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.` | Full spec, 1 SKU, exact 2 boxes of 100 -> `DRAFT`. |
| `DM-010` | Atelier Sud | `Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.` | Same as `DM-009` (no alias) -> `DRAFT`. |

## 5. ERP Branch Decision (Week 1)

- **Default mode:** `ERP_MODE=mock`.
- **Odoo 19 status:** No sandbox database or External JSON-2 API credentials provisioned.
- **Reporting commitment:** If no Odoo 19 sandbox with valid API access is available by S31, `Q18` will be recorded as *No access* and the README will state: *"ERP integration tested against a mock adapter."*
