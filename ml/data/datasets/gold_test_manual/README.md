# Independent Handwritten Gold Holdout (`gold_test_manual`)

This directory stores the **sealed, independently written** French RFQ evaluation set used **once** in Phase 6 to report final headline numbers for DevisMatch AI v2.0.

## Rules (Strict Anti-Leakage)

1. **Never generate from `ml/data/generator.py` or copy templates from `ml/data/lexicons.py`.**
2. **Never feed into training, hyperparameter tuning, or calibration.**
3. **Never inspect error details and retrain/re-run on this split** without versioning a new holdout (`gold_test_manual_v2`).
4. **Never mount into `backend/` or `frontend/` Docker containers** (enforced by `backend/tests/test_isolation.py`).
5. **Lock with SHA-256** (`--write-sha256`) before running the final benchmark.

## Sealed Holdout Summary (`200` lines + `40` raw emails)

- [x] `clean` (20 lines)
- [x] `typos_ocr` (30 lines: AZERTY typos, dropped accents, `0/o`, `1/l`, glued `250pcs`, `M6x20mm`)
- [x] `synonyms_norms` (44 lines: `BTR`, `DIN 912/933/7991`, `ISO 4762/4017/10642`, `NF E`, `304`, `316L`, `A4-80`, `TFHC`, `hexa`, `imbus`)
- [x] `reordered_prose` (23 lines: conversational/forwarded phrasing, unusual slot order, French number words)
- [x] `distractor_numbers` (20 lines: delivery dates, postal codes, phone numbers, PO/chantier IDs, prices, percentages, prompt-injection text)
- [x] `negation_and_conflict` (36 lines: `"pas de A2"`, `"sauf TH"`, conflicting head/grade, `"2 boîtes de 50, soit 150 pièces"`)
- [x] `ambiguous_missing` (37 lines: bare `"inox"` -> `MATERIAL_AMBIG`, missing qty/length/thread/head, `"4 boîtes"` without pack size)
- [x] `unseen_oov_refs_dims` (34 lines: novel `client_ref` codes, `M3`, `M10`, `M12`, `M14`, `M16`, `M20`, `55 mm`, `100 mm`, `1.4435`, `316Ti`)
- [x] `multi_line_email` (40 emails, 274 raw lines: `95 ITEM_LINE`, `50 CONTEXT_META`, `129 NON_ITEM_NOISE`)

### Sealed SHA-256 Checksums

- `gold_lines.jsonl` (`200` rows, `0` overlaps with synthetic/legacy splits): `75fa2e2d825916600f95b3a8d1e30cb60f5a5b5c5719c93cbedd0d397e6be811`
- `gold_emails.jsonl` (`40` emails / `274` lines): `ae2c8be5c361209598004e7cca4cadf517b5ee0be6d38a4f2ee9a2a095c1303d`

## Inline Markup Format

Compile annotated `.txt` files into validated exact-offset JSONL:

```powershell
python -m ml.data.parse_inline_gold `
  --input ml/data/datasets/gold_test_manual/gold_lines.txt `
  --output ml/data/datasets/gold_test_manual/gold_lines.jsonl `
  --split gold_test_manual `
  --write-sha256

python -m ml.data.parse_inline_gold `
  --mode email `
  --input ml/data/datasets/gold_test_manual/gold_emails.txt `
  --output ml/data/datasets/gold_test_manual/gold_emails.jsonl `
  --split gold_test_manual `
  --write-sha256
```

### Example Line Block

```text
# id: GOLD-0001
# slices: synonyms_norms, negation_and_conflict, distractor_numbers
# customer: cust_atelier_sud
# route: DRAFT
# sku: CHC-06-020-A4
Pour le chantier Lyon 69003, il me faut [100|QTY:100] [vis|UNIT:PIECE] [BTR|HEAD:CHC] [M6|THREAD:6]x[20|LENGTH:20] en [316L|GRADE:A4] ([pas de A2|NEGATED_ATTR]), livraison avant le 15/05/2026.

# id: GOLD-0002
# slices: ambiguous_missing, typos_ocr
# customer: cust_atelier_nord
# route: CLARIFY
[250|QTY:250][pcs|UNIT:PIECE] tete [cylindriqe 6 pans creux|HEAD:CHC] [m6|THREAD:6]x[20mm|LENGTH:20] en [inox|MATERIAL_AMBIG]
```

### Example Email Block

```text
=== EMAIL GOLD-EM-001 ===
META|Objet : Demande de prix urgente - dossier 4812
NOISE|Bonjour l'équipe,
META|Merci de nous chiffrer pour livraison semaine 22 :
ITEM|- 100 vis BTR M6x20 en 316L
ITEM|- 4 boîtes de 50 DIN 933 M8x30 A2
NOISE|Bien cordialement,
NOISE|Sophie Martin | Tél 06 44 12 88 09
NOISE|SIRET 412 889 102 00018
```

## Entity Tag Quick Reference (11 Labels)

| Tag | Canonical Type | Example |
|---|---|---|
| `CLIENT_REF` | uppercase alnum (`V17`) | `[V-17\|CLIENT_REF:V17]` |
| `HEAD` | `CHC` \| `TH` \| `FHC` | `[BTR\|HEAD:CHC]`, `[DIN 933\|HEAD:TH]` |
| `THREAD` | `int` (mm) | `[M6\|THREAD:6]`, `[Ø8\|THREAD:8]` |
| `LENGTH` | `int` (mm) | `[20\|LENGTH:20]`, `[25 mm\|LENGTH:25]` |
| `GRADE` | `A2` \| `A4` | `[316L\|GRADE:A4]`, `[A2-70\|GRADE:A2]` |
| `MATERIAL_AMBIG` | *(none)* | `[inox\|MATERIAL_AMBIG]` |
| `QTY` | `int` (pieces) | `[250\|QTY:250]`, `[1 000\|QTY:1000]` |
| `BOX_QTY` | `int` (boxes) | `[4\|BOX_QTY:4]` |
| `UNITS_PER_BOX` | `int` (pcs/box) | `[50\|UNITS_PER_BOX:50]` |
| `UNIT` | `PIECE` \| `BOX` | `[pcs\|UNIT:PIECE]`, `[boîtes\|UNIT:BOX]` |
| `NEGATED_ATTR` | *(none)* | `[pas de A2\|NEGATED_ATTR]` |
