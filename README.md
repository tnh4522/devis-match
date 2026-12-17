# DevisMatch AI v2.0 · Self-Hosted Pure-AI French RFQ-to-Quote Workbench

> **100% self-hosted, zero-LLM-API** AI system and full-stack B2B workbench that transforms messy French industrial quote emails (RFQs) into audited, ERP-ready quotations — powered by **custom self-built ML/DL models** running locally on CPU (`< 50 ms`, `$0.00` API cost) and protected by strictly deterministic financial and commercial guardrails.

[![Zero External LLM API](https://img.shields.io/badge/External%20LLM%20APIs-0%20(%240.00)-brightgreen)](#1-project-goals--objectives)
[![CPU ONNX Inference](https://img.shields.io/badge/Serving-CPU%20ONNX%20%3C50ms-blue)](#4-extraction-evaluation-report-v200-final)
[![Tests](https://img.shields.io/badge/Tests-201%20Passed%20(156%20BE%20%2B%2045%20ML)-success)](#7-reproducing-the-ml-pipeline-ml--tests)
[![Holdout Protocol](https://img.shields.io/badge/Eval-One--Shot%20Sealed%20Holdout-orange)](#4-extraction-evaluation-report-v200-final)

---

## 1. Project Goals & Objectives

**DevisMatch AI v2.0** was built to solve a real B2B industrial NLP engineering problem end-to-end—without outsourcing intelligence to cloud LLM APIs:

1. **Zero external LLM API dependency (`$0.00` marginal cost, 100% private):** Permanently remove all third-party LLM SDKs (`google-genai`, Gemini API keys — see [docs/adr/001-replace-gemini.md](docs/adr/001-replace-gemini.md)) at both **data generation** and **inference** time, keeping sensitive buyer RFQs and customer pricing strictly on-premise.
2. **Build, train, and rigorously compare a 5-tier self-hosted AI ladder:** Prove empirically how each modeling paradigm behaves under real industrial noise rather than guessing:
   - **`M0` Regex Baseline** (frozen v1.0 deterministic rules)
   - **`M1` Linear-Chain CRF** + char-ngram TF-IDF canonicalizer (`0.5 MB`)
   - **`M2` Custom PyTorch `Char-CNN + BiLSTM-CRF` + Span Multi-Task Heads** trained **100% from scratch** (`2.84M` params, `2.7 MB` INT8)
   - **`M3` Fine-Tuned `camembert-base` + CRF + Span Multi-Task Heads** with sensitivity-guided mixed-precision ONNX quantization (`146.6 MB`)
   - **`M4` Calibrated `M3`** (Temperature Scaling + per-field selective abstention thresholds `tau_f`)
   - Plus **Stage 1** (Email Line Intent classifier) and **Stage 3** (Contrastive Bi-Encoder semantic candidate reranker replacing lexical RapidFuzz).
3. **Enforce a strict AI-vs-Deterministic commercial safety boundary:** Use probabilistic AI *only* where human language is messy (line filtering, verbatim span extraction, attribute canonicalization, semantic ranking), while keeping financial arithmetic, tenant-scoped customer alias lookup, conflict blocking, buyer pack-rounding consent, approval separation of duties, and ERP export **100% deterministic**.
4. **Deliver transparent, reproducible extraction reporting:** Provide automated offline Markdown/HTML/JSON reports, 36 diagnostic charts (slice F1, per-field heatmaps, calibration reliability, risk-coverage, latency Pareto), a Model Card, a Dataset Card, and a live interactive **`4. AI Reports`** dashboard + side-by-side comparison playground in the web workbench.

---

## 2. What DevisMatch AI v2.0 Does

DevisMatch automates the daily **RFQ-to-Quote triage workflow** for inside-sales engineers quoting incoming French B2B requests (raw multi-line emails, pasted text, or uploaded `.xlsx` spreadsheets).

### 2.1 End-to-End 3-Stage AI + Deterministic Pipeline

```text
Raw French B2B Email / Spreadsheet (.xlsx) / Pasted Lines
  │
  ├─► [Stage 1 · Self-Hosted AI] Email Line Intent Classifier (TF-IDF + LR · 0.25 MB · ~2.2 ms/email)
  │     └─ Classifies every line: ITEM_LINE | CONTEXT_META | NON_ITEM_NOISE
  │        (keeps audit trail, strips greetings, SIRET, phone numbers, legal footers from quoting)
  │
  ├─► [Stage 2 · Self-Hosted AI] Pluggable Extraction Engine (CPU ONNX / CRF · zero torch in backend)
  │     ├─ Generic zero-regex Unicode pre-tokenization (100.0% exact char-offset alignment)
  │     ├─ 11 BIOES span entity types (45 tags): CLIENT_REF, HEAD, THREAD, LENGTH, GRADE,
  │     │  MATERIAL_AMBIG ("inox" without A2/A4), QTY, BOX_QTY, UNITS_PER_BOX, UNIT, NEGATED_ATTR
  │     ├─ Multi-task canonical heads: HEAD (CHC|TH|FHC), GRADE (A2|A4), UNIT (PIECE|BOX)
  │     └─ Calibrated confidence marginals + selective abstention -> explicit CLARIFY if uncertain
  │
  ├─► [Deterministic Commercial & Financial Guardrails] (Zero AI Math · Zero Alias Leakage)
  │     ├─ Customer-scoped alias lookup: (catalog_version_id, customer_id, normalized_ref)
  │     ├─ Spec conflict & negation blocking -> CONFLICT (sku = null, exact diff + French question)
  │     ├─ Bare "inox" & incomplete specs -> CLARIFY (never silently substitutes A2 for A4)
  │     ├─ Exact integer-cent box pricing + ceiling rounding -> PACK_REVIEW (awaits buyer consent)
  │     └─ Optimistic locking (409), Sales vs Approver SoD, safe XLSX & idempotent Odoo 19 ERP export
  │
  ├─► [Stage 3 · Self-Hosted AI] Contrastive Bi-Encoder Semantic Reranker (MiniLM-L12 INT8 · ~10 ms)
  │     └─ Semantically ranks eligible CLARIFY candidates (e.g. "BTR" -> CHC #1 where RapidFuzz fails)
  │
  └─► [Active-Learning Feedback Loop]
        └─ Human overrides in `review_events` export to JSONL (`ml/data/export_feedback.py`) for retraining
```

### 2.2 Concrete Examples of What It Handles

#### Example A — Messy Multi-Line French B2B Email (Synonyms, Typos, Negations, Distractors, Bare `inox`)
```text
Objet : Demande de devis urgente - Chantier Lyon 69003
Bonjour l'équipe,
- 100 vis BTR M6x20 en 316L (pas de A2), livraison avant le 18/05/2026
- 250pcs tete cylindriqe 6 pans creux m6x20mm en inox
Bien cordialement, Jean Dupont | Tél. 06 12 34 56 78 | SIRET 412 889 102 00018
```
- **Stage 1** isolates strictly the 2 `ITEM_LINE` rows and ignores subject, greeting, phone, and SIRET.
- **Line 1 (`BTR`, `316L`, `pas de A2`, `69003`, `18/05/2026`):** Stage 2 extracts `QTY=100`, `HEAD=CHC` (from `BTR`), `THREAD=6`, `LENGTH=20`, `GRADE=A4` (from `316L`), marks `pas de A2` as `NEGATED_ATTR` (zero negation leakage), ignores postal code/date distractors -> resolves **`CHC-06-020-A4`** (`DRAFT`).
- **Line 2 (`250pcs`, `tete cylindriqe`, bare `inox`):** Stage 2 handles glued quantity + AZERTY typo (`HEAD=CHC`) and tags `inox` as `MATERIAL_AMBIG` (`grade=null`) -> safely holds in **`CLARIFY`** with a ready-to-send French question asking `A2` vs `A4`.

#### Example B — Multi-Tenant Alias & Pack-Rounding Guardrail (`V-17`)
Input sent verbatim by two different buyers: **`Bonjour, merci de chiffrer 250 vis réf. V-17.`**

| Case | Customer | Scoped Alias SKU | Pack Math | Route & Total (EUR HT) |
|---|---|---|---|---|
| `DM-001` | **Atelier Nord** | `CHC-06-020-A2` | `3 × 100 = 300 pcs` (`+50` extra) | **`PACK_REVIEW`** — `36.00 EUR` (blocked until buyer consents to 300 pcs) |
| `DM-002` | **Atelier Sud** | `CHC-06-020-A4` | `5 × 50 = 250 pcs` (`0` extra) | **`DRAFT`** — `45.00 EUR` (ready for approval) |
| `DM-003` | **Atelier Nord** *(+ `en inox A4`)* | `null` | `null` | **`CONFLICT`** — `A4` contradicts Nord's `A2` alias (`sku = null`) |

### 2.3 Strict Responsibility Boundary (AI vs. Deterministic Code)

| Capability | Owner | Design Rationale |
|---|---|---|
| Raw email line filtering (`ITEM_LINE` / `META` / `NOISE`) | **AI (Stage 1 TF-IDF + LR)** | Handles varied signatures, greetings, and headers in `2.2 ms/email` |
| Span extraction (`11` entity types) & canonicalization | **AI (Stage 2 `M1`–`M4`)** | Generalizes across typos, DIN/ISO/NF E synonyms, reordered prose, negations |
| Confidence calibration & selective abstention | **AI (`M4` Temp. Scaling + `tau_f`)** | Converts uncertain predictions into safe `CLARIFY` abstentions |
| Candidate ranking when attributes are missing | **AI (Stage 3 Bi-Encoder ONNX)** | Bridges industrial synonym gaps (`BTR` <-> `tête cylindrique 6 pans creux`) |
| Alias scoping, conflict detection, integer-cent pricing, box rounding, consents, SoD approvals, XLSX/ERP export | **100% Deterministic Backend** | Zero risk of hallucinated prices, cross-tenant alias leaks, or duplicate ERP orders |

---

## 3. Real-World Applications — Where It Applies

Although the reference catalog models **French stainless-steel industrial fasteners** (`CHC`/`TH`/`FHC`, `A2`/`A4`, `M3`–`M20`), the **3-stage self-hosted AI + deterministic ERP guardrail architecture** applies directly to any B2B technical sales and procurement workflow processing unstructured quote requests:

| Industry / Sector | Typical Messy Buyer Input | Commercial Traps Solved by This Architecture | Target Users & ERP Integration |
|---|---|---|---|
| **Industrial Fasteners & Hardware** *(implemented)* | `100 vis BTR M6x20 316L (pas de A2)`, `4 boîtes DIN 933 M8x30`, private ref `V-17` | Grade substitution (`A2` vs `A4`), full-box rounding disputes, cross-customer ref leakage | Inside sales teams · Odoo, SAP Business One, Sage X3, Dynamics 365 |
| **MRO & Industrial Supply Distributors** | Multi-line plant maintenance emails mixing brand refs, SKUs, and urgent site delivery notes | Filtering email noise, resolving private customer part codes, preventing wrong-spec shipments | Technical sales reps & quote desks · ERP quotation intake |
| **Plumbing, HVAC & Hydraulic Fittings** | `DN25`, `1"1/4`, `PN16`, `laiton`/`inox 316L`, elbows, flanges, valves in free-text emails | Pressure/material spec conflicts, pack-quantity conversions, ambiguous material grades | Wholesale distributors & B2B order entry teams |
| **Electrical Switchgear & Cabling** | `disjoncteur 16A courbe C`, `U1000 R2V 3G2.5`, drum/reel lengths, Schneider/Legrand aliases | Ambiguous pole/curve specs (`CLARIFY`), drum/coil UoM mismatches, brand-to-SKU reranking | Electrical wholesalers & project estimators |
| **Automotive, Machinery & Agro Spare Parts** | OEM part numbers + noisy technician descriptions + typoed dimensions in forwarded threads | OOD part-number detection (`CLIENT_REF`), semantic synonym matching, audit-logged overrides | Aftermarket parts desks & service centers |
| **Custom Metal / Plastics Fabrication Job Shops** | Mixed email RFQs with alloy codes (`304L`, `1.4404`, `6061-T6`), dimensions, and negations | Extracting exact technical parameters with verbatim evidence before human engineering sign-off | Estimating engineers & quoting managers |

### Why Self-Hosted CPU AI Matters for Real B2B Enterprises
- **Data Privacy & Commercial Confidentiality:** Buyer RFQs contain proprietary customer codes, project sites, and negotiated prices that many European industrial SMEs cannot legally or contractually send to external LLM APIs.
- **Predictable Economics & Latency:** `$0.00` per-request inference cost and **`3–47 ms` p95 latency on standard CPU servers** (no GPU required in production; runs inside a lightweight `873 MB` CPU Docker container).
- **Auditability & Safe Failure:** Every extracted value links back to exact `[start, end)` verbatim character offsets and a calibrated probability; uncertain or conflicting lines fail closed to human review instead of silently creating a wrong quote.

---

## 4. Extraction Evaluation Report (`v2.0.0-final`)

### 4.1 Evaluation Protocol & Anti-Leakage Discipline
- **Single frozen one-shot run:** Executed **once** on clean frozen commit **`0f9ea2f`** (`dirty: False`, `0` external LLM calls, `$0.00`). Neither model weights nor calibration thresholds were touched after scoring `test_synth_ood` or `gold_test_manual`.
- **Zero-LLM dataset generation & strict separation:** Synthetic splits (`12,000` train / `2,000` dev / `2,500` OOD test + `1,650` raw emails) were generated programmatically (`generator_uses_llm_api: false`, seed `42`) with **disjoint template families (`24 / 6 / 6`)** and **`0` duplicate texts** across splits. `gold_test_manual` (`200` lines + `40` raw emails) was authored independently and locked via SHA-256 (`75fa2e2d8259...` / `ae2c8be5c361...`) before evaluation.
- **Statistical rigor:** Paired bootstrap resampling (`n = 1,000`) for 95% confidence intervals vs `M0 Regex`, strict `seqeval` IOBES span F1, 9 canonical slot F1s, bare-`"inox"` hallucination rate, negation safety rate, downstream `CatalogV1Oracle` wrong-draft count, Expected Calibration Error (ECE), and single-line CPU latency (`Intel Core i5-10300H`, 4 ONNX threads).
- **Full auto-generated reports:**
  - Markdown report (6 splits, all tables): [reports/published/v2.0.0-final/extraction_report.md](reports/published/v2.0.0-final/extraction_report.md)
  - Self-contained HTML report (embedded charts): [reports/published/v2.0.0-final/extraction_report.html](reports/published/v2.0.0-final/extraction_report.html)
  - Machine-readable JSON & Reranker benchmark: [summary.json](reports/published/v2.0.0-final/summary.json) · [reranker_eval.json](reports/published/v2.0.0-final/reranker_eval.json)

---

### 4.2 Headline Benchmark — Sealed Handwritten Holdout (`gold_test_manual`, `n = 200`)

| Model | Strict Span F1 | Relaxed F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Null Halluc. | Inox Halluc. | Neg. Safety | Wrong Drafts | Draft Recall | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 0.8547 | 0.8566 | 0.8483 | 0.8855 | 0.4450 | 1.06% | 23.53% | 66.67% | **4** | 29.90% | 0.0172 | 0.21 | 0.0 |
| **M1 CRF** | 0.9785 | **0.9912** | **0.9907** | 0.9925 | 0.9450 | **0.45%** | **0.00%** | **100.00%** | **0** | **93.81%** | 0.0095 | 3.44 | 0.5 |
| **M2 BiLSTM-CRF (scratch)** | **0.9803** | 0.9903 | 0.9878 | **0.9934** | **0.9650** | 0.60% | **0.00%** | **100.00%** | **0** | 92.78% | 0.0169 | 8.43 | 2.7 |
| **M3 CamemBERT-MTL** | 0.9761 | 0.9887 | 0.9869 | 0.9921 | 0.9550 | 0.60% | **0.00%** | 95.24% | 2 | 91.75% | 0.0191 | 36.36 | 146.6 |
| **M4 CamemBERT Calibrated** | 0.9761 | 0.9887 | 0.9863 | 0.9894 | 0.9200 | **0.45%** | **0.00%** | 95.24% | 1 | 86.60% | **0.0033** | 30.17 | 146.6 |

- **Paired Bootstrap 95% CI vs `M0 Regex` (`n = 1,000`) on `gold_test_manual`:**
  - `M2 BiLSTM-CRF`: **`+0.1079` Slot Micro-F1** (`[+0.0878, +0.1310]`) · **`+0.5200` Line Exact** (`[+0.4500, +0.5950]`)
  - `M1 CRF`: **`+0.1070` Slot Micro-F1** (`[+0.0867, +0.1302]`) · **`+0.5000` Line Exact** (`[+0.4250, +0.5750]`)
  - `M3 CamemBERT-MTL`: **`+0.1066` Slot Micro-F1** (`[+0.0861, +0.1291]`) · **`+0.5100` Line Exact** (`[+0.4400, +0.5800]`)
  - `M4 CamemBERT Calibrated`: **`+0.1039` Slot Micro-F1** (`[+0.0838, +0.1258]`) · **`+0.4750` Line Exact** (`[+0.4100, +0.5500]`)

---

### 4.3 Difficulty-Slice Breakdown on `gold_test_manual` (Canonical Slot Micro-F1)

| Difficulty Slice | Count | M0 Regex (v1.0) | M1 CRF | M2 BiLSTM-CRF | M3 CamemBERT-MTL | M4 CamemBERT Cal. |
|---|---:|---:|---:|---:|---:|---:|
| `clean` | 20 | **1.0000** | 0.9956 | **1.0000** | **1.0000** | **1.0000** |
| `typos_ocr` | 30 | 0.7843 | 0.9973 | **1.0000** | **1.0000** | 0.9973 |
| `synonyms_norms` | 44 | 0.7606 | **0.9798** | 0.9761 | 0.9744 | 0.9685 |
| `reordered_prose` | 23 | 0.8136 | 0.9814 | 0.9926 | **1.0000** | 0.9963 |
| `distractor_numbers` | 20 | 0.9143 | 0.9911 | **0.9956** | 0.9867 | 0.9867 |
| `negation_and_conflict` | 36 | 0.8615 | 0.9953 | 0.9976 | 0.9976 | **1.0000** |
| `ambiguous_missing` | 37 | 0.9405 | 0.9973 | **1.0000** | **1.0000** | 0.9973 |
| `unseen_oov_refs_dims` | 34 | 0.9387 | **0.9913** | **0.9913** | **0.9913** | 0.9883 |

---

### 4.4 Out-of-Distribution (`test_synth_ood`, `n = 2,500`), Validation (`dev_synth`, `n = 2,000`) & Legacy v1.0 Regression

| Model | `test_synth_ood` Span F1 | `test_synth_ood` Slot Macro-F1 | `test_synth_ood` OOD `client_ref` F1 | `test_synth_ood` Line Exact | `test_synth_ood` Wrong Drafts | `dev_synth` Wrong Drafts | `legacy_v1_challenge` Exact (12) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 0.7042 | 0.6181 | 0.3831 | 0.1680 | 19 | 12 | 0.7500 (9/12) |
| **M1 CRF** | 0.9609 | 0.9216 | 0.3957 | 0.8572 | **1** | **0** | **1.0000 (12/12)** |
| **M2 BiLSTM-CRF (scratch)** | 0.9658 | 0.9215 | 0.4174 | **0.8908** | 3 | **0** | **1.0000 (12/12)** |
| **M3 CamemBERT-MTL** | **0.9680** | 0.9347 | 0.5698 | 0.8796 | 6 | 1 | **1.0000 (12/12)** |
| **M4 CamemBERT Calibrated** | **0.9680** | **0.9348** | **0.5936** | 0.8196 | 3 | **0** | **1.0000 (12/12)** |

*Also verified on `legacy_v1_dev` (`n = 40`) and `legacy_v1_test` (`n = 20`): all 4 AI models (`M1`–`M4`) achieved **`0` wrong drafts** and **`100.0%` Draft Recall**.*

---

### 4.5 Stage 1 (Email Intent) & Stage 3 (Semantic Bi-Encoder Reranker)

| Stage & Model | Evaluation Split | Baseline Metric | Self-Hosted AI Metric | Gain | p95 CPU Latency |
|---|---|---|---|---:|---:|
| **Stage 1: `intent_tfidf_lr`** (`0.25 MB`) | `gold_test_manual` (40 emails / 274 lines) | Naive Macro-F1 `0.1716` | Macro-F1 **`0.9548`** · `ITEM_LINE` F1 **`0.9896`** (`100%` recall) | `+78.3 pts` | `2.21 ms/email` |
| **Stage 1: `intent_tfidf_lr`** (`0.25 MB`) | `test_synth_ood` (250 emails / 2,498 lines) | Naive Macro-F1 `0.1715` | Macro-F1 **`0.9479`** · `ITEM_LINE` F1 **`0.9983`** | `+77.6 pts` | `3.30 ms/email` |
| **Stage 3: `reranker_biencoder_v2`** (`112.8 MB` INT8) | `gold_test_manual` (71 hard queries) | RapidFuzz Recall@1 `0.5352` · MRR@5 `0.7207` | Recall@1 **`0.9577`** · MRR@5 **`0.9765`** · NDCG@5 **`0.9826`** | **`+42.3 pts` R@1** | `10.19 ms/query` |
| **Stage 3: `reranker_biencoder_v2`** (`112.8 MB` INT8) | `test_synth_ood` (500 hard queries) | RapidFuzz Recall@1 `0.6180` · MRR@5 `0.7723` | Recall@1 **`0.9520`** · MRR@5 **`0.9720`** · NDCG@5 **`0.9791`** | **`+33.4 pts` R@1** | `13.55 ms/query` |
| **Stage 3 Probe: `CH-002`** | `"100 vis BTR M6x20 inox A4."` | RapidFuzz ranked `CHC-06-020-A4` **#3/3 (dead last)** | Bi-Encoder ranked **`CHC-06-020-A4` #1 (`0.9329` vs `0.6482`)** | **Solved** | `~10 ms` |

---

### 4.6 Key Engineering Ablations & Visual Extraction Charts

- **Exact-Offset Pre-Tokenization (`100.0%` vs `93.55%`):** Raw `camembert-base` SentencePiece offsets broke on compound industrial strings (`M6x20`, `250pcs`, `DIN912,`), achieving only `93.55%` alignment on `dev_synth + legacy_v1_dev`. Using generic zero-regex `unicode_pretokenize` + `is_pretokenized=True` + `torch.gather` first-subword pooling achieved **`100.00%` exact alignment**.
- **Sensitivity-Guided Mixed-Precision ONNX Quantization (`M3`, `dev_synth` `n = 400`):** Naive `QInt8` quantization suffered a `-14.26 pt` F1 collapse (`0.9932 -> 0.8506`, `10` wrong drafts) due to AVX2 `int16` accumulator saturation + RoBERTa outlier channels on Intel Comet Lake (non-VNNI). Keeping only `layer.10`, `layer.11`, and `emission` in FP32 while quantizing layers `0..9` + embeddings to per-channel `QUInt8` (`reduce_range=True`) restored Span F1 to **`0.9928` (`-0.04%` vs FP32)**, `0` wrong drafts, cutting size **`420.1 MB -> 146.6 MB`** (`2.87x`) and p95 latency **`114.7 ms -> 47.3 ms`** (`2.4x`).
- **Practical Model Selection Takeaway:** **`M2` (`Char-CNN + BiLSTM-CRF` from scratch, `2.7 MB`, `8.4 ms`)** is the overall speed/size/safety Pareto champion for short character-dense industrial specs (`96.5%` Line Exact, `0` wrong drafts on `gold_test_manual`), while **`M4` (`CamemBERT Calibrated`, `146.6 MB`, `30 ms`, `ECE = 0.0033`)** is recommended for heavily reordered prose and novel OOD `client_ref` codes (`+17.6` pts over `M2` on `test_synth_ood`).

| Difficulty Slice Breakdown (`gold_test_manual`) | Accuracy vs CPU Latency & Size Pareto (`gold_test_manual`) |
|---|---|
| ![Slice F1](reports/published/v2.0.0-final/assets/gold_test_manual_slice_f1.png) | ![Latency Pareto](reports/published/v2.0.0-final/assets/gold_test_manual_latency_pareto.png) |
| **Calibration Reliability Diagram (`gold_test_manual`)** | **Selective Risk-Coverage Curve (`gold_test_manual`)** |
| ![Reliability](reports/published/v2.0.0-final/assets/gold_test_manual_reliability.png) | ![Risk Coverage](reports/published/v2.0.0-final/assets/gold_test_manual_risk_coverage.png) |
| **Per-Field Canonical Slot Heatmap (`test_synth_ood`)** | **HEAD & GRADE Confusion Matrices (`gold_test_manual`)** |
| ![Per-Field Heatmap](reports/published/v2.0.0-final/assets/test_synth_ood_per_field_heatmap.png) | ![Confusion Matrices](reports/published/v2.0.0-final/assets/gold_test_manual_confusion_matrices.png) |

---

## 5. Interactive Workbench UI (4 Screens)

The React 19 + TypeScript workbench provides four integrated operational and evaluation screens:

1. **`1. New Request` (`/`)** — Paste raw multi-line French emails with **Smart Email Parsing** (Stage 1 intent filtering), pick any self-hosted model (`M0`–`M4`), or upload validated `.xlsx` sheets.
2. **`2. Line Review` (`/rfqs/:id`)** — Inspect verbatim color-coded evidence spans with calibrated confidence badges (`NEGATED_ATTR` red strikethrough, `MATERIAL_AMBIG` amber highlight), resolve conflicts/pack rounding, log human overrides, and download per-RFQ extraction reports (`CSV`/`JSON`).
3. **`3. Quote & Export` (`/quotes/:id`)** — Separation-of-duties approval (`sales` vs `approver`), safe French `.xlsx` quote export (formula-injection escaped), and idempotent ERP export ledger (mock or Odoo 19 Community sandbox).
4. **`4. AI Reports` (`/reports`)** — Built-in extraction report viewer serving `reports/published/v2.0.0-final/` (benchmark tables, slice heatmap, PNG charts, downloadable `.md`/`.html`), loaded model registry with SHA-256 checksums, and a **Live Side-by-Side Model Comparison Playground** (`POST /extract/compare`) across `M0`–`M4`.

| Whole-box pack review (`PACK_REVIEW`) | Alias specification conflict (`CONFLICT`) | Approved quote & ERP ledger |
|---|---|---|
| ![Pack review](demo/01-pack-review.png) | ![Conflict](demo/02-conflict.png) | ![Quote and ERP](demo/03-quote-and-erp.png) |

---

## 6. 100% Offline Quickstart (Zero API Keys Required)

**Prerequisites:** Docker Desktop (Compose v2). For local ML training/tests: Python 3.11+ and Node.js 22+.

```powershell
# 1. Copy environment template (no external API keys required!)
Copy-Item .env.example .env

# 2. Verify local self-hosted model bundles (or download a release archive with SHA-256)
python scripts/download_models.py --verify-only

# 3. Start PostgreSQL 16, CPU-only FastAPI backend (port 8000), and React/Nginx UI (port 5173)
docker compose up -d --build

# 4. Run Alembic migrations (6 migrations, 14 tables) and ingest catalog v1 (120 SKUs)
docker compose exec api alembic upgrade head
docker compose exec api python -m app.catalog.ingest --data-dir /data/catalog
# Optional expanded catalog v2 (378 SKUs, 4 customers, 24 aliases):
# docker compose exec api python -m app.catalog.ingest --data-dir /data/catalog_v2

# 5. Smoke-check health, loaded AI models, and V-17 multi-tenant demo
Invoke-RestMethod http://localhost:8000/health
Invoke-RestMethod http://localhost:8000/models
docker compose exec api python -m app.matching.demo_v17 --all
```

Open **http://localhost:5173** and visit **`4. AI Reports`** to explore the `v2.0.0-final` extraction reports and compare `M0`–`M4` side-by-side live.

---

## 7. Reproducing the ML Pipeline (`ml/`) & Tests

Training dependencies (`torch`, `transformers`, `onnx`) live strictly inside `ml/` and are **never** installed in `backend/` or Docker runtime containers (enforced statically by `backend/tests/test_isolation.py`).

```powershell
# 1. Create isolated ML environment (local CUDA GPU or CPU)
python -m venv ml/.venv
.\ml\.venv\Scripts\pip.exe install -e "ml[train,dev]"

# 2. Generate zero-LLM datasets (12k train / 2k dev / 2.5k OOD test + 1,650 raw emails)
$env:PYTHONPATH = "."
.\ml\.venv\Scripts\python.exe -m ml.data.split_and_validate --config ml/configs/data_gen.yaml

# 3. Train Stage 1 Intent + M1 CRF + M2 BiLSTM-CRF (scratch) + M3/M4 CamemBERT-MTL + Stage 3 Reranker
.\ml\.venv\Scripts\python.exe -m ml.models.line_intent --config ml/configs/intent_tfidf.yaml
.\ml\.venv\Scripts\python.exe -m ml.models.m1_crf --config ml/configs/m1_crf.yaml
.\ml\.venv\Scripts\python.exe -m ml.training.train_ner --config ml/configs/m2_bilstm_crf.yaml
.\ml\.venv\Scripts\python.exe -m ml.training.calibrate --bundle-dir artifacts/models/m2_bilstm_crf_v2
.\ml\.venv\Scripts\python.exe -m ml.training.train_ner --config ml/configs/m3_camembert_mtl.yaml
.\ml\.venv\Scripts\python.exe -m ml.training.calibrate --bundle-dir artifacts/models/m3_camembert_mtl_v2
.\ml\.venv\Scripts\python.exe -m ml.models.reranker --config ml/configs/reranker_biencoder.yaml

# 4. Run extraction & ranking evaluation suite
.\ml\.venv\Scripts\python.exe -m ml.eval.run_benchmark --run-id local-dev --models m0_regex m1_crf m2_bilstm_crf m3_camembert_mtl m4_camembert_calibrated --splits dev_synth legacy_v1_dev legacy_v1_challenge
.\ml\.venv\Scripts\python.exe -m ml.eval.eval_reranker --splits dev_synth

# 5. Active-learning loop: export human review overrides from PostgreSQL/SQLite for next training cycle
.\ml\.venv\Scripts\python.exe -m ml.data.export_feedback --database-url "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
```

Cloud GPU users can run the exact same training pipeline in [ml/notebooks/train_colab.ipynb](ml/notebooks/train_colab.ipynb) (Colab/Kaggle T4).

### Lint, Test Suites & Frontend Build
```powershell
cd backend
.\.venv\Scripts\ruff.exe check app tests alembic ../scripts ../evaluation ../ml
.\.venv\Scripts\pytest.exe -q              # 156 passed (isolation, migrations, pricing, live ONNX AI bundles, feedback loop)
cd ..
.\ml\.venv\Scripts\pytest.exe -q ml/tests  # 45 passed (BIOES schema, anti-leakage, PyTorch/NumPy CRF parity)
cd frontend && npm ci && npm run build     # TypeScript strict check + Vite production build
```

---

## 8. Optional Local Odoo 19 Community Sandbox (`Q18`)

Odoo 19 runs inside an optional Compose profile (`odoo`) so the default stack stays lightweight and offline:

```powershell
docker compose --profile odoo run --rm -T odoo -d odoo_sandbox -i sale_management --without-demo=all --stop-after-init
docker compose --profile odoo up -d --wait odoo
.\backend\.venv\Scripts\python.exe scripts/setup_odoo_sandbox.py
.\backend\.venv\Scripts\python.exe scripts/verify_odoo_q18.py --database-url "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
```

---

## 9. Repository Structure

- `ml/` — Isolated ML package (`schema.py`, `postprocess.py`, zero-LLM generator & email composer, SHA-256-sealed `gold_test_manual`, `M1`–`M4` + Stage 1/3 models, mixed-precision ONNX export, calibration, evaluation & plotting harness, Colab notebook)
- `backend/` — Lightweight CPU-only FastAPI backend (`onnxruntime` + `tokenizers` + `python-crfsuite`; zero `torch`/`transformers`/LLM SDKs), Alembic (`6` migrations, `14` tables), deterministic matching/pricing/approvals/ERP adapters
- `frontend/` — React 19 + TypeScript workbench (**New Request**, **Line Review**, **Quote & Export**, **AI Reports**)
- `reports/published/v2.0.0-final/` — Sanitized committed extraction report (`summary.json`, `.md`, `.html`, `reranker_eval.json`, 36 PNG charts) served directly by `/reports/benchmarks`
- `data/catalog/` & `data/catalog_v2/` — Catalog v1 (`120` SKUs) and optional Catalog v2 (`378` SKUs, built via `scripts/build_catalog_v2.py`)
- `scripts/` — Model SHA-256 verifier/downloader (`download_models.py`), catalog v2 builder, acceptance checks (`Q01`–`Q18`)

---

## 10. Honest Limitations & Documentation Index

- **Synthetic / simulated corpus:** Training splits (`12,000` lines + `1,200` emails) are generated programmatically (`0` LLM APIs) and `gold_test_manual` (`200` lines + `40` emails) consists of human-authored simulated French B2B RFQs (no proprietary customer emails or PII). Production deployment requires fine-tuning on anonymized historical emails via `ml/data/export_feedback.py`.
- **OOD calibration shift:** Temperature scaling + selective abstention halved `M3`'s wrong drafts across holdouts (`6->3` OOD, `2->1` gold), confirming practical risk reduction while honestly showing that dev-fitted thresholds do not guarantee `0` errors under arbitrary unseen distribution shifts without human review.
- **Scope exclusions:** No scanned PDF/image OCR, live IMAP inbox auto-sync, live inventory lookup, contract discounts, VAT/shipping, multi-currency, automated email dispatch, or production SSO/JWT auth (demo role headers are used locally).

### Documentation
- [docs/model-card.md](docs/model-card.md) — Model Card (architectures, mixed-precision quantization ablation, calibration, one-shot metrics, model selection guide)
- [docs/dataset-card.md](docs/dataset-card.md) — Dataset Card (zero-LLM synthesis, SHA-256 splits, 9 slices, anti-leakage controls, honest disclosure)
- [docs/case-study.md](docs/case-study.md) — Portfolio Case Study (v1.0 -> v2.0 Pure-AI evolution & measured findings)
- [docs/adr/001-replace-gemini.md](docs/adr/001-replace-gemini.md) — ADR 001: Replacing Cloud Gemini API with Self-Hosted CPU ONNX Models
- [reports/published/v2.0.0-final/extraction_report.md](reports/published/v2.0.0-final/extraction_report.md) · [extraction_report.html](reports/published/v2.0.0-final/extraction_report.html) — Complete 6-split extraction evaluation report
- [docs/api-contract.md](docs/api-contract.md) · [docs/data-contract.md](docs/data-contract.md) · [docs/decision-policy.md](docs/decision-policy.md) · [docs/review-flow.md](docs/review-flow.md)
