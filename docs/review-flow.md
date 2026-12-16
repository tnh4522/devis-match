# Reviewer Workflow and Screen Wireframes (S01)

## 1. End-to-End Flow

```mermaid
flowchart LR
    A["1. New Request (Intake)\nSelect customer + paste text / XLSX"] --> B["2. Line Review\nInspect evidence, resolve blockers"]
    B --> C{"All lines ready?"}
    C -- "No (CONFLICT / NO_MATCH / CLARIFY / unconsented PACK_REVIEW)" --> B
    C -- "Yes" --> D["3. Quote & Export\nSnapshot prices, approve, export XLSX / ERP"]
```

## 2. Screen 1 — New Request (Intake)

- Required customer selector (`Atelier Nord`, `Atelier Sud`) bound to stable `customer_id`.
- Input mode: paste French text (one line per item, blank lines ignored, difficult lines preserved verbatim) or upload XLSX template (`line_no`, `request_fr`, max 1 MB and 50 lines, rejecting formula cells, duplicate `line_no`, and empty rows).
- Preview table allowing line-split review before clicking **Analyze Request** (`POST /rfqs` -> `POST /rfqs/{id}/analyze`).
- Optional RFQ-level `notes` field for greetings or general terms (internal only, never exported).

## 3. Screen 2 — Line Review

```text
+-----------------------------------------------------------------------+
| RFQ #12 · Atelier Nord · Catalog v1 · RFQ version: v1                 |
| Status: BLOCKED (1 of 2 lines requires action)                        |
| Filters: [All (2)] [Blocked (1)] [PACK_REVIEW (1)] [DRAFT (1)]        |
+-------------------------------+---------------------------------------+
| Lines                         | Line #1 Details                       |
|                               |                                       |
| > #1 [PACK_REVIEW]            | Original French text (verbatim):      |
|   250 vis réf. V-17           | "Bonjour, merci de chiffrer [250] vis |
|   CHC-06-020-A2 · 36.00 EUR   |  réf. [V-17]."                        |
|   (+50 pcs pending consent)   |                                       |
|                               | Extracted fields & provenance:        |
|   #2 [DRAFT]                  |  - client_ref: V-17  ("V-17")         |
|   200 vis CHC M6x20 A2        |  - requested : 250   ("250 vis")      |
|   CHC-06-020-A2 · 24.00 EUR   |  - alias     : CHC-06-020-A2 (Nord)   |
|                               |                                       |
|                               | Quantities & pricing (kept separate): |
|                               |  Requested : 250 pcs                  |
|                               |  Proposed  : 3 boxes = 300 pcs (+50)  |
|                               |  Box price : 12.00 EUR HT             |
|                               |  Line total: 36.00 EUR HT             |
|                               |                                       |
|                               | Buyer question (FR): [Copy]           |
|                               | Pack consent panel:                   |
|                               |  Source: [Customer email ...]         |
|                               |  Consented qty: [300]                 |
|                               |  [Accept 300 pcs] [Reject]            |
+-------------------------------+---------------------------------------+
| Internal only: ranked eligible candidates, rejected near-matches,     |
| unverified AI suggestions, and append-only audit log (review_events). |
+-----------------------------------------------------------------------+
```

## 4. Allowed Actions by Line Status

| Line status | **Sales** actions | **Approver** actions | Blocks quote export? |
|---|---|---|---|
| `NO_MATCH` | Add sourced attribute overrides or select SKU with required reason | View only | **Yes** |
| `CONFLICT` | Record customer reply (override attributes) or select SKU with reason; re-evaluate | View only | **Yes** |
| `CLARIFY` | Fill missing attribute (with reason) or choose candidate; re-evaluate | View only | **Yes** |
| `PACK_REVIEW` (pending/rejected) | Record accepted `proposed` qty with `consent_source`, or reject / change `requested` | View only | **Yes** |
| `PACK_REVIEW` (valid consent) | Editing line bumps version and invalidates prior consent | Approve quote | No |
| `DRAFT` | Edit with reason (bumps version, re-evaluates) | Approve quote | No |
| `TECHNICAL_ERROR` | Re-run analysis after resolving the issue | View only | **Yes** |

## 5. Screen 3 — Quote & Export

- Displays the snapshotted quote table using standard French quote export headings (`Référence`, `Désignation`, `Conditionnement`, `Nb de boîtes`, `Quantité livrée`, `Prix HT / boîte`, `Total HT`) and total `EUR HT`.
- Preserves each source line separately (never merges duplicate SKUs across lines).
- Displays snapshotted `catalog_version` and warns if the active catalog changed before approval or export.
- **Approve** is restricted to the `approver` role (different actor from the quote creator), enforced by the backend with `expected_version`.
- **Download Excel (.xlsx)** and **Create ERP Draft** are enabled only when the quote is `APPROVED` and still matches the latest RFQ version and active catalog prices.
- Internal notes, cost prices, AI suggestions, and RapidFuzz scores are never exported.
