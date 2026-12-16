# Case Study — DevisMatch AI v2.0: Self-Hosted Pure-AI French RFQ-to-Quote Automation

> Re-architected a French B2B industrial fastener RFQ-to-Quote workbench from a regex + optional cloud Gemini prototype (`v1.0`) into a **100% self-hosted, zero-LLM-API AI system (`v2.0`)** featuring custom neural models trained from scratch (`Char-CNN + BiLSTM-CRF`), fine-tuned French Transformers (`CamemBERT-MTL`) with sensitivity-guided mixed-precision ONNX quantization, temperature-scaled selective prediction, and a contrastive Bi-Encoder semantic reranker — all running locally on CPU in `< 50 ms`.

---

## 1. Project Goal, Business Problem & Real-World Applications

### The Operational Problem
Inside sales engineers at European industrial distributors (stainless-steel fasteners, MRO hardware, piping/HVAC fittings, electrical components) spend hours every day copying unstructured French buyer emails into ERP quotations. Real B2B emails mix:
- **Customer-specific private codes (`V-17`)** whose meaning depends strictly on the buyer (`Atelier Nord` -> `CHC-06-020-A2`, `100 pcs/box`; `Atelier Sud` -> `CHC-06-020-A4`, `50 pcs/box`);
- **Industrial norm synonyms & abbreviations** (`BTR`, `DIN 912`, `ISO 4762`, `NF E 25-125`, `316L`, `1.4404`, `A4-80`, `TFHC`, `imbus`);
- **OCR/keyboard noise & messy formatting** (`250pcs`, `tete cylindriqe`, `m6x20mm`, `in0x`, French number words `"deux cent cinquante"`);
- **Dangerous commercial traps**: bare `"inox"` without specifying `A2` vs `A4`, negations (`"pas de A2"`), conflicting specifications (`"A2 ou A4"`), box/piece math mismatches (`"2 boîtes de 50, soit 150 pièces"`), distractor numbers (postal codes, dates, prices, prompt-injection suffixes), and multi-line email noise (signatures, SIRET, legal footers).

### Why We Removed Cloud LLM APIs Completely (`docs/adr/001-replace-gemini.md`)
In `v1.0`, calling `gemini-3.5-flash-lite` on hard French lines took `3,179 ms` p95, incurred per-token API billing, sent buyer RFQs to a third-party cloud endpoint, and could not provide token-level calibrated probability marginals. **DevisMatch AI v2.0** removes `google-genai` and all external LLM APIs permanently — proving that compact, domain-specialized, self-hosted ML/DL models beat regex baselines dramatically while running **100% offline on CPU** at `$0.00` marginal API cost and full GDPR/commercial privacy.

### Real-World Transferability
The architecture (`Stage 1 Email Intent -> Stage 2 Span+Multi-Task NER/CRF + Calibration -> Deterministic Commercial Guardrails -> Stage 3 Semantic Bi-Encoder Reranker -> Active-Learning Feedback Loop`) applies directly to any B2B technical distributor quoting from email/Excel: fasteners, bearings, hydraulic fittings, electrical switchgear, industrial valves, and spare parts.

---

## 2. Three Costly Commercial Failure Modes — And Our Hybrid AI + Deterministic Guardrails

DevisMatch AI v2.0 enforces a **strict boundary between probabilistic AI extraction and deterministic commercial safety**:

| Responsibility | Owner | Why |
|---|---|---|
| Email line filtering (`ITEM_LINE` / `CONTEXT_META` / `NON_ITEM_NOISE`) | **AI (Stage 1 TF-IDF + LR)** | Separates product rows from greetings, SIRET, dates, and footers in `2–3 ms/email` |
| Verbatim span extraction (`11` entities / `45` BIOES tags) & canonicalization (`HEAD`, `GRADE`, `UNIT`) | **AI (Stage 2 `M1`–`M4`)** | Learns typos, DIN/ISO/NF E synonyms, reordered prose, negations, and distractors without brittle regex |
| Calibrated confidence & selective abstention | **AI (`M4` Temp. Scaling + `tau_f`)** | Converts low-confidence predictions into explicit `CLARIFY` abstentions instead of silent guesses |
| Candidate ranking on incomplete lines (`CLARIFY`) | **AI (Stage 3 Bi-Encoder ONNX)** | Maps `"vis BTR M6x20 inox A4"` -> `CHC-06-020-A4` #1 (`0.933` cosine) where RapidFuzz fails |
| Alias scoping, conflict detection, integer-cent box math, consent, approval SoD, idempotent ERP/Excel export | **100% Deterministic Backend** | Zero risk of cross-customer alias leakage, floating-point rounding bugs, or duplicate Odoo drafts |

1. **Failure Mode 1 — Cross-customer alias leakage & specification conflicts:** Aliases are strictly scoped to `(catalog_version_id, customer_id, normalized_ref)`. Every attribute extracted from the text is checked against the alias SKU; any mismatch fails closed to `CONFLICT` with `sku = null` and a French clarification question.
2. **Failure Mode 2 — Bare `"inox"` hallucination & negation leakage:** `MATERIAL_AMBIG` and `NEGATED_ATTR` are first-class BIOES entity types in our ML schema. On `gold_test_manual`, `M0 Regex` hallucinated grades on `23.53%` of ambiguous `"inox"` mentions and leaked `33.33%` of negated attributes (`"pas de A2"`); our `M1`/`M2` models cut both to **`0.00%` inox hallucination** and **`100.0%` negation safety**.
3. **Failure Mode 3 — Silent box rounding, UoM mismatch & duplicate ERP orders:** Integer-cent pricing, integer ceiling box division, explicit buyer consent (`PACK_REVIEW`), optimistic locking (`409`), separation of duties on approvals, safe XLSX formula escaping, and idempotent box-only ERP export (verified on local `mock` and `odoo:19` Community JSON-2) remain 100% deterministic.

---

## 3. Deep ML Engineering Highlights

### 3.1 Exact-Offset Unicode Pre-Tokenization (`100.0%` vs `93.55%` Alignment)
Raw `camembert-base` SentencePiece tokenization merges compound industrial specs (`M6x20`, `250pcs`, `DIN912,`), causing only **`93.55%`** span alignment on `dev_synth + legacy_v1_dev`. Feeding generic zero-regex `unicode_pretokenize` word tokens via `is_pretokenized=True` and pooling first subwords via `torch.gather` yielded **`100.00%` exact span alignment** across both `M2` and `M3`, sharing one pure-NumPy CRF Viterbi + Forward-Backward marginal decoder in CPU ONNX serving.

### 3.2 Sensitivity-Guided Mixed-Precision ONNX Quantization (`+14.2` pts Recovery)
Exporting `M3` (`camembert-base`) to ONNX FP32 achieved **`100/100` (`1.0000`)** exact Viterbi tag parity with PyTorch (`max_emission_diff = 2.6e-5`). However, naive dynamic `QInt8` quantization collapsed strict span F1 on `dev_synth` (`n = 400`) from **`0.9932 -> 0.8506`** (`10` wrong drafts) due to AVX2 `int16` accumulator saturation + RoBERTa activation channel outliers on non-VNNI Intel CPUs (`i5-10300H`):
- Step 1 (`quant_pre_process` + per-channel `QUInt8` + `reduce_range=True`): recovered **+13.57 pts** (`0.8506 -> 0.9863`, `0` wrong drafts).
- Step 2 (layer sensitivity ablation excluding `layer.10`, `layer.11`, and `emission`): recovered **+0.65 pts** to **`0.9928`** (within **`0.04%`** of FP32 `0.9932`), cutting bundle size **`420.1 MB -> 146.6 MB`** (`2.87x`) and p95 latency **`114.7 ms -> 47.3 ms`** (`2.4x`).

---

## 4. Measured One-Shot Benchmark Results (Frozen Commit `0f9ea2f`, `dirty: False`)

Evaluated **once** across all `5` extraction tiers (`M0`–`M4`), Stage 1 Email Intent, and Stage 3 Semantic Reranker on `6` splits (`4,772` RFQ lines + `490` emails). Zero external LLM API calls (`$0.00`).

### 4.1 Sealed Handwritten Holdout (`gold_test_manual`, `n = 200`)

| Model | Strict Span F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Inox Halluc. | Neg. Safety | Wrong Drafts | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 0.8547 | 0.8483 | 0.8855 | 0.4450 | 23.53% | 66.67% | 4 | 0.0172 | 0.21 | 0.0 |
| **M1 CRF** | 0.9785 | **0.9907** | 0.9925 | 0.9450 | **0.00%** | **100.00%** | **0** | 0.0095 | 3.44 | 0.5 |
| **M2 BiLSTM-CRF (scratch)** | **0.9803** | 0.9878 | **0.9934** | **0.9650** | **0.00%** | **100.00%** | **0** | 0.0169 | 8.43 | 2.7 |
| **M3 CamemBERT-MTL** | 0.9761 | 0.9869 | 0.9921 | 0.9550 | **0.00%** | 95.24% | 2 | 0.0191 | 36.36 | 146.6 |
| **M4 CamemBERT Calibrated** | 0.9761 | 0.9863 | 0.9894 | 0.9200 | **0.00%** | 95.24% | 1 | **0.0033** | 30.17 | 146.6 |

### 4.2 Sealed Synthetic OOD Holdout (`test_synth_ood`, `n = 2,500`) & `legacy_v1_challenge` (`n = 12`)
- **`test_synth_ood` (`n = 2,500`):** `M0 Regex` dropped to `16.80%` line exact (`19` wrong drafts). **`M2 BiLSTM-CRF`** achieved the highest line exact (**`89.08%`**, `+72.3` pts vs `M0`), while **`M4 CamemBERT Calibrated`** achieved the highest Strict Span F1 (**`0.9680`**), highest Slot Macro-F1 (**`0.9348`**), and dominated unseen OOD `client_ref` extraction (**`0.5936`** vs `0.4174` `M2` / `0.3957` `M1` — `+17.6` pts!) while halving `M3`'s wrong drafts (`6 -> 3`) and cutting ECE (`0.0178 -> 0.0121`).
- **`legacy_v1_challenge` (`n = 12`):** All 4 self-built AI models (`M1`–`M4`) hit **`100.0%` (`12/12`)** exact match and `0` wrong drafts at `3.06–24.5 ms` p95 (vs `75.0%` for `M0` Regex and `3,179 ms` for v1.0 Gemini).

### 4.3 Stage 1 Intent & Stage 3 Semantic Reranker (`CH-002` Case Study)
- **Stage 1 (`intent_tfidf_lr`, `0.25 MB`):** `0.9548` Macro-F1 and **`0.9896` `ITEM_LINE` F1** (`100%` recall) on `gold_test_manual` emails at `2.21 ms/email` (vs `0.1716` naive baseline).
- **Stage 3 (`reranker_biencoder_v2`, `112.8 MB` INT8):** On `CH-002` (`"100 vis BTR M6x20 inox A4."`), RapidFuzz ranked the true SKU `CHC-06-020-A4` **dead last (#3 of 3, score `42.9`)** behind `TH` and `FHC`. Our InfoNCE fine-tuned Bi-Encoder ranked **`CHC-06-020-A4` #1 (`0.9329` cosine)** with a `+0.285` margin, lifting `Recall@1` across `gold_test_manual` (`n = 71`) from **`0.5352 -> 0.9577` (`+42.3` pts)** and `MRR@5` from **`0.7207 -> 0.9765`** at `10.2 ms` CPU latency.

### 4.4 Key Architectural Finding: Bigger Is Not Always Strictly Better
Our 5-tier controlled ablation revealed an insightful production trade-off:
- **`M2` (`Char-CNN + BiLSTM-CRF`, `2.84M` params from scratch, `2.7 MB`, `8.4 ms`)** wins the overall accuracy/latency/safety Pareto frontier on short, character-heavy industrial lines (`96.5%` line exact, `0` wrong drafts on `gold_test_manual`) because character CNN filters natively capture `M6x20`, `316L`, `din933`, and AZERTY typos without subword fragmentation.
- **`M4` (`CamemBERT-MTL Calibrated`, `146.6 MB`, `30 ms`)** excels when inputs contain unseen OOD customer reference codes (`+17.6` pts on `test_synth_ood` `client_ref`) or heavily reordered French prose, with the lowest calibrated ECE (`0.0033`).

---

## 5. Honest Limitations & Production Roadmap

- **Synthetic training corpus:** Training data (`12,000` lines + `1,200` emails) is programmatically generated (`0` LLM APIs) and `gold_test_manual` (`200` lines + `40` emails) consists of simulated human-authored French B2B requests. Production deployment requires fine-tuning on anonymized real distributor emails via the built-in `ml/data/export_feedback.py` human-override loop.
- **OOD calibration shift:** Calibration halved `M3`'s wrong drafts on every holdout (`1->0` dev, `6->3` OOD, `2->1` gold), confirming that selective abstention improves safety while honestly demonstrating that dev-fitted thresholds cannot guarantee `0` errors under arbitrary OOD shift without human review.
- **Out of scope for v2.0:** PDF/image OCR, live IMAP inbox auto-sync, real-time stock checks, VAT/contract discounts, multi-currency, automated email sending, and SSO/JWT production auth.
