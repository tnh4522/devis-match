# Independent Handwritten Gold Holdout (`gold_test_manual`)

This directory stores the **sealed, independently written** French RFQ evaluation set used **once** in Phase 6 to report final headline numbers for DevisMatch AI v2.0.

## Rules (Strict Anti-Leakage)

1. **Never generate from `ml/data/generator.py` or copy templates from `ml/data/lexicons.py`.**
2. **Never feed into training, hyperparameter tuning, or calibration.**
3. **Never inspect error details and retrain/re-run on this split** without versioning a new holdout (`gold_test_manual_v2`).
4. **Never mount into `backend/` or `frontend/` Docker containers** (enforced by `backend/tests/test_isolation.py`).
5. **Lock with SHA-256** (`--write-sha256`) before running the final benchmark.

## Target Coverage Checklist (~250–300 lines + ~40–50 raw emails)

- [ ] `clean` (~25 lines)
- [ ] `typos_ocr` (~40 lines: AZERTY typos, dropped accents, `0/o`, `1/l`, glued `250pcs`, `M6x20mm`)
- [ ] `synonyms_norms` (~45 lines: `BTR`, `DIN 912/933/7991`, `ISO 4762/4017/10642`, `NF E`, `304`, `316L`, `A4-80`, `TFHC`, `hexa`, `imbus`)
- [ ] `reordered_prose` (~35 lines: conversational/forwarded phrasing, unusual slot order)
- [ ] `distractor_numbers` (~35 lines: delivery dates, postal codes, phone numbers, PO/chantier IDs, prices, percentages, prompt-injection text)
- [ ] `negation_and_conflict` (~30 lines: `"pas de A2"`, `"sauf TH"`, conflicting head/grade, `"4 boîtes de 50, soit 250 pcs"`)
- [ ] `ambiguous_missing` (~30 lines: bare `"inox"` -> `MATERIAL_AMBIG`, missing qty/length/thread/head, `"4 boîtes"` without pack size)
- [ ] `unseen_oov_refs_dims` (~30 lines: novel `client_ref` codes, `M3`, `M7`, `M14`, `21 mm`, `55 mm`, `100 mm`)
- [ ] `multi_line_email` (~40–50 emails, ~800–1,000 raw lines with greetings, signatures, SIRET, disclaimers)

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
