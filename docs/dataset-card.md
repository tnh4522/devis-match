# Dataset Card — DevisMatch AI v2.0 French Industrial RFQ Corpus

## 1. Dataset Summary

The **DevisMatch AI v2.0** corpus is a **100% zero-LLM-API** French B2B Request-for-Quotation (RFQ) dataset created for training, calibrating, and evaluating self-hosted information extraction, email line-intent classification, and semantic candidate reranking models in the stainless-steel industrial fastener domain.

- **Zero external LLM APIs used:** Neither training splits nor evaluation splits were generated with GPT, Gemini, Claude, or any hosted LLM API (`generator_uses_llm_api: false`).
- **Exact character-offset supervision:** Synthetic splits are constructed compositionally via `SegmentBuilder` (`ml/data/generator.py`), guaranteeing mathematically exact `[start, end)` character spans with zero regex alignment heuristics.
- **Independent handwritten holdout (`gold_test_manual`):** `200` realistic French RFQ lines and `40` raw multi-line B2B emails authored independently outside `generator.py` / `lexicons.py` and SHA-256 sealed before one-shot final evaluation.
- **Honest disclosure:** All data is synthetic or human-authored simulated B2B prose; **no proprietary customer emails or PII** are included.

---

## 2. Split Composition & Sealed SHA-256 Checksums

| Split | Path | Purpose | Records | Email Records (Lines) | Disjoint Template Families | SHA-256 (prefix) |
|---|---|---|---:|---:|---:|---|
| `train_synth` | `ml/data/datasets/generated/train_synth.jsonl` | Model training (`M1`, `M2`, `M3`, Stage 1, Stage 3) | `12,000` | `1,200` (`11,870`) | `24` (`fam_tr_01..24`) | `67863f00447d...` |
| `dev_synth` | `ml/data/datasets/generated/dev_synth.jsonl` | Model selection, early stopping, temperature scaling & `tau_f` calibration | `2,000` | `200` (`1,978`) | `6` (`fam_dv_01..06`) | `24607945d773...` |
| `test_synth_ood` | `ml/data/datasets/generated/test_synth_ood.jsonl` | Sealed synthetic OOD generalization benchmark (unseen refs, dims, norms, phrasing) | `2,500` | `250` (`2,498`) | `6` (`fam_te_01..06`) | `30b39da56590...` |
| `gold_test_manual` | `ml/data/datasets/gold_test_manual/gold_lines.jsonl` | **Sealed independent handwritten holdout** (one-shot final headline benchmark) | `200` | `40` (`274`) | `200` independent manual | `75fa2e2d8259...` (emails: `ae2c8be5c361...`) |
| `legacy_v1_dev` | `ml/data/datasets/legacy_v1/legacy_v1_dev.jsonl` | Backward-compatibility regression (`DM-001`..`DM-040`) | `40` | — | v1.0 legacy | — |
| `legacy_v1_challenge` | `ml/data/datasets/legacy_v1/legacy_v1_challenge.jsonl` | v1.0 hard-case benchmark (`CH-001`..`CH-012`) | `12` | — | v1.0 legacy | — |
| `legacy_v1_test` | `ml/data/datasets/legacy_v1/legacy_v1_test.jsonl` | v1.0 blind test regression (`DM-041`..`DM-060`) | `20` | — | v1.0 legacy | — |

Synthetic splits are deterministically reproducible via:

```powershell
python -m ml.data.split_and_validate --config ml/configs/data_gen.yaml
```

---

## 3. Three-Tier Annotation Schema (`ml/schema.py`, v2.0.0)

### Tier 1 — Email Line Intent (`3` classes)
- `ITEM_LINE`: Product request lines to parse and quote (e.g., `"- 100 vis BTR M6x20 en 316L"`).
- `CONTEXT_META`: Subject headers, delivery dates, PO/site references, and quoting instructions (`"Objet : Demande de devis urgente"`).
- `NON_ITEM_NOISE`: Greetings, sign-offs, phone/email signatures, SIRET/legal footers, forwarded headers.

### Tier 2 — Span-Level Entities (`11` types -> `45` BIOES tags)
`CLIENT_REF`, `HEAD`, `THREAD`, `LENGTH`, `GRADE`, `MATERIAL_AMBIG` (bare `"inox"` / `"acier inoxydable"` without grade), `QTY`, `BOX_QTY`, `UNITS_PER_BOX`, `UNIT`, and `NEGATED_ATTR` (e.g., `"pas de A2"`, `"éviter TH"`).

### Tier 3 — Canonical Multi-Task Attributes & Slots (`9` graded slots)
- Categorical multi-task heads: `HEAD ∈ {NONE, CHC, TH, FHC}`, `GRADE ∈ {NONE, A2, A4}`, `UNIT ∈ {NONE, PIECE, BOX}`.
- Deterministic span-parsed numeric/alnum slots: `client_ref`, `thread_mm`, `length_mm`, `requested`, `boxes_requested`, `units_per_box` (supporting compact digits, French thousands spacing `1 000`, and French number words `"deux cent cinquante"`).

---

## 4. Difficulty Slices & Distribution

Every record is tagged with one or more of `9` tracked difficulty slices so evaluation reports expose failure modes transparently rather than hiding them in a single aggregate F1:

| Slice | Description | `train_synth` | `dev_synth` | `test_synth_ood` | `gold_test_manual` |
|---|---|---:|---:|---:|---:|
| `clean` | Standard French industrial RFQ phrasing | 2,204 | 381 | 312 | 20 |
| `typos_ocr` | AZERTY keyboard swaps, dropped accents, `0/o`, `1/l`, glued `250pcs`, `M6x20mm` | 3,805 | 647 | 1,157 | 30 |
| `synonyms_norms` | `BTR`, `DIN 912/933/7991`, `ISO 4762/4017/10642`, `NF E`, `304`, `316L`, `1.4404`, `A4-80`, `TFHC`, `imbus` | 5,806 | 913 | 1,188 | 44 |
| `reordered_prose` | Non-canonical slot order, conversational clauses, French number words | 1,195 | 189 | 260 | 23 |
| `distractor_numbers` | Postal codes, dates, phone numbers, PO/lot IDs, prices, percentages, prompt-injection suffixes | 2,676 | 448 | 501 | 20 |
| `negation_and_conflict` | Negated grades/heads (`"pas de A2"`), conflicting specs (`"A2 ou A4"`), box/piece math conflicts | 1,304 | 195 | 286 | 36 |
| `ambiguous_missing` | Bare `"inox"` (`MATERIAL_AMBIG`), boxes without pack size, missing head/thread/length/qty | 1,656 | 283 | 324 | 37 |
| `unseen_oov_refs_dims` | Disjoint OOD `client_ref` formats (`XQ-902`, `MNT-781`), unseen dimensions (`M3x8`, `M10x40`, `M20x100`), rare grades (`1.4435`, `316Ti`) | 0 | 0 | 1,151 | 34 |
| `multi_line_email` | Raw French B2B emails with subject, intro, bullets, signatures, SIRET, confidentiality footers | 1,200 emails | 200 emails | 250 emails | 40 emails |

---

## 5. Anti-Leakage & Data Governance Controls

1. **Template-family disjointness:** `24` train families, `6` dev families, and `6` OOD test families are strictly disjoint (`leakage_check: "passed"` in `ml/data/datasets/generated/manifest.json`).
2. **Lexicon & OOD separation:** `test_synth_ood` introduces held-out customer reference patterns, out-of-catalog dimensions, and rare industrial norms never sampled in `train_synth` or `dev_synth`.
3. **Zero text overlap verified:** Automated cross-split deduplication guarantees `0` exact text overlaps between `train_synth`, `dev_synth`, `test_synth_ood`, `gold_test_manual`, and all `legacy_v1` splits.
4. **Static runtime isolation:** `backend/tests/test_isolation.py` statically verifies that neither `backend/app/` nor `frontend/src/` references `gold_test_manual`, `test_synth_ood`, or raw evaluation workbooks, and `docker-compose.yml` never mounts `ml/data/` into runtime containers.
5. **Sanitized published reports:** `publish_safe_report` strips raw holdout texts and `errors.csv` before writing `reports/published/v2.0.0-final/` so holdout phrasing never leaks into public web UI artifacts.

---

## 6. Known Dataset Limitations

- **Synthetic stylistic ceiling:** Although programmatic noise (`typos_ocr`, `reordered_prose`, `distractor_numbers`, adversarial prompt injections) is substantially harder than v1.0, real distributor inboxes include HTML tables, forwarded quote chains, bilingual Franglais attachments, and idiosyncratic ERP part prefixes not fully captured by synthetic generators.
- **Stage 1 `CONTEXT_META` vs `NON_ITEM_NOISE` boundary:** In `ml/data/email_composer.py`, conversational intro sentences are sampled stochastically between `CONTEXT_META` and `NON_ITEM_NOISE`, creating an irreducible ~5% ambiguity between those two non-item classes while keeping `ITEM_LINE` precision/recall at `0.98–1.00`.
- **Catalog expansion (`catalog v2`):** Alongside default `data/catalog/` (`120` SKUs, `2` customers, `12` aliases), `scripts/build_catalog_v2.py` provides an optional `data/catalog_v2/` (`378` SKUs across `M3`–`M12`, `4` customers, `24` aliases) for larger-scale stress testing.
