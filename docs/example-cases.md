# Manual Example Cases (S01)

This document works through 6 core cases (`DM-001`, `DM-002`, `DM-003`, `DM-005`, `DM-007`, `DM-009`) by hand and verifies how outcomes change when switching the customer or stainless grade. All amounts are in **EUR excluding tax (HT)** using exact integer cents.

## Reference Formula

```text
boxes       = (requested + pack_qty - 1) // pack_qty
proposed    = boxes * pack_qty
extra       = proposed - requested
total_cents = boxes * price_cents_box
route       = "DRAFT" if extra == 0 else "PACK_REVIEW"
```

## Relevant Catalog & Alias Data

- **Client reference `V-17`:**
  - `Atelier Nord` (`cust_atelier_nord`) -> `CHC-06-020-A2`
  - `Atelier Sud` (`cust_atelier_sud`) -> `CHC-06-020-A4`
- **SKUs:**
  - `CHC-06-020-A2`: *Vis à tête cylindrique à six pans creux M6 × 20 mm inox A2* · `pack_qty = 100` · `12.00 EUR` (`1200` cents/box)
  - `CHC-06-020-A4`: *Vis à tête cylindrique à six pans creux M6 × 20 mm inox A4* · `pack_qty = 50` · `9.00 EUR` (`900` cents/box)
- **Catalog lengths:** `12, 16, 20, 25, 30` mm (`22` mm does not exist).

---

## 1. `DM-001` — Atelier Nord · Partial Box (`PACK_REVIEW`)

- **Input:** `Bonjour, merci de chiffrer 250 vis réf. V-17.`
- **Customer:** `Atelier Nord` (`cust_atelier_nord`)
- **Extracted:** `requested = 250`, `client_ref = "V-17"`.
- **Alias lookup:** `(cust_atelier_nord, "V-17")` -> `CHC-06-020-A2`.
- **Pricing:** `boxes = 3`, `proposed = 300`, `extra = +50`, `total_cents = 3600` (**36.00 EUR HT**).
- **Result:** `PACK_REVIEW` · `WHOLE_BOX_CONFIRMATION_REQUIRED` · `can_export = false`.
- **Buyer question (FR):** *"Ces vis sont vendues par boîtes de 100. Acceptez-vous 3 boîtes, soit 300 pièces pour 36 € HT ?"*
- **Switching customer to Atelier Sud:** becomes `DM-002` (`A4`, `DRAFT`, `45.00 EUR HT`).
- **Adding grade `A4`:** becomes `DM-003` (`CONFLICT`, null SKU and price).

## 2. `DM-002` — Atelier Sud · Exact Boxes (`DRAFT`)

- **Input:** `Bonjour, merci de chiffrer 250 vis réf. V-17.`
- **Customer:** `Atelier Sud` (`cust_atelier_sud`)
- **Alias lookup:** `(cust_atelier_sud, "V-17")` -> `CHC-06-020-A4`.
- **Pricing:** `boxes = 5`, `proposed = 250`, `extra = 0`, `total_cents = 4500` (**45.00 EUR HT**).
- **Result:** `DRAFT` · `EXACT_BOX_MATCH` · Pending human approval (`can_export = false` until approved).
- **Switching customer to Atelier Nord:** becomes `DM-001` (`PACK_REVIEW`, `36.00 EUR HT`).
- **Adding grade `A2`:** conflicts with `CHC-06-020-A4` -> `CONFLICT`.

## 3. `DM-003` — Atelier Nord · Spec Conflict (`CONFLICT`)

- **Input:** `Devis pour 250 vis réf. V-17 en inox A4, svp.`
- **Alias lookup:** `(cust_atelier_nord, "V-17")` -> `CHC-06-020-A2` (`grade = A2`).
- **Conflict:** requested `grade = A4` != mapped `grade = A2`.
- **Result:** `CONFLICT` · `ALIAS_SPEC_CONFLICT` · `sku = null`, all box/price fields `null` (`requested = 250`).
- **Buyer question (FR):** *"Votre référence V-17 correspond à l'inox A2, mais votre demande indique A4. Quelle nuance devons-nous retenir ?"*
- **Switching customer to Atelier Sud (`DM-004`):** matches `A4` -> `DRAFT`, `45.00 EUR HT`.
- **Changing grade to `A2`:** matches `CHC-06-020-A2` -> `PACK_REVIEW` (300 pcs, `36.00 EUR HT`).

## 4. `DM-005` — Atelier Nord · Missing Grade (`CLARIFY`)

- **Input:** `Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?`
- **Extracted:** `head = CHC`, `thread_mm = 6`, `length_mm = 20`, `grade = null` (bare `"inox"` never implies `A2`), `requested = 250`.
- **Candidates:** `CHC-06-020-A2`, `CHC-06-020-A4`.
- **Result:** `CLARIFY` · `MISSING_GRADE` · `sku = null`, all price fields `null`.
- **Buyer question (FR):** *"Souhaitez-vous de l'inox A2 ou A4 ?"*
- **Switching customer to Atelier Sud (`DM-006`):** unchanged (`CLARIFY`).

## 5. `DM-007` — Atelier Nord · Unsupported Length (`NO_MATCH`)

- **Input:** `Merci de chiffrer 250 vis CHC M6 × 22 en inox A2.`
- **Extracted:** `head = CHC`, `thread_mm = 6`, `length_mm = 22`, `grade = A2`, `requested = 250`.
- **Candidates:** `0` (never snap 22 mm to 20 or 25 mm).
- **Result:** `NO_MATCH` · `NO_CATALOG_MATCH` · `sku = null`, all price fields `null`.

## 6. `DM-009` — Atelier Nord · Spec-Only Match (`DRAFT`)

- **Input:** `Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.`
- **Candidates:** `CHC-06-020-A2` (`pack_qty = 100`, `1200` cents/box).
- **Pricing:** `boxes = 2`, `proposed = 200`, `extra = 0`, `total_cents = 2400` (**24.00 EUR HT**).
- **Result:** `DRAFT` · `EXACT_BOX_MATCH`.
- **Multi-line quote check (`Q13`):** Combining `DM-001` (consented 300 pcs = `36.00 EUR`) + `DM-009` (200 pcs = `24.00 EUR`) yields **2 separate quote lines**, `5` boxes, `500` pieces, and **`60.00 EUR HT`** total.

---

## Summary Table

| Case | Customer | Route | SKU | Requested | Pack | Boxes | Proposed | Extra | Total EUR HT |
|---|---|---|---|---:|---:|---:|---:|---:|---:|
| `DM-001` | Atelier Nord | `PACK_REVIEW` | `CHC-06-020-A2` | 250 | 100 | 3 | 300 | +50 | 36.00 |
| `DM-002` | Atelier Sud | `DRAFT` | `CHC-06-020-A4` | 250 | 50 | 5 | 250 | 0 | 45.00 |
| `DM-003` | Atelier Nord | `CONFLICT` | `—` | 250 | `—` | `—` | `—` | `—` | `—` |
| `DM-005` | Atelier Nord | `CLARIFY` | `—` | 250 | `—` | `—` | `—` | `—` | `—` |
| `DM-007` | Atelier Nord | `NO_MATCH` | `—` | 250 | `—` | `—` | `—` | `—` | `—` |
| `DM-009` | Atelier Nord | `DRAFT` | `CHC-06-020-A2` | 200 | 100 | 2 | 200 | 0 | 24.00 |
