# DevisMatch AI v2.0 · Self-Hosted Pure-AI French RFQ-to-Quote Workbench

> **100% self-hosted, zero-LLM-API** B2B industrial RFQ extraction, semantic reranking, and deterministic quote automation workbench. Built and benchmarked end-to-end across a **5-tier model ladder (`M0` Regex -> `M1` CRF -> `M2` Custom PyTorch Char-CNN + BiLSTM-CRF from scratch -> `M3` Fine-Tuned `camembert-base` + CRF Multi-Task -> `M4` Calibrated Selective Prediction)** plus a **Stage 1 Email Intent Classifier** and **Stage 3 Contrastive Bi-Encoder Semantic Reranker** — all served locally on CPU via ONNX Runtime (`< 50 ms`, `$0.00` API cost).

- **Zero external LLM APIs:** `google-genai` and all cloud LLM keys are completely removed at both data-generation and runtime (`docs/adr/001-replace-gemini.md`). Enforced statically by `backend/tests/test_isolation.py`.
- **One-shot sealed holdout headline (`gold_test_manual`, `n = 200`, frozen commit `0f9ea2f`, `dirty: False`):**
  - **`M2` Char-CNN + BiLSTM-CRF (trained from scratch, `2.7 MB` INT8, `8.4 ms` CPU):** **`96.50%` Line Exact** (`+52.0` pts vs `M0` Regex `44.50%`), **`0.9803` Strict Span F1**, **`0.9934` Slot Micro-F1**, **`0.00%` bare-inox hallucination**, **`100.0%` negation safety**, **`0` wrong drafts**.
  - **`M4` Calibrated CamemBERT-MTL (`146.6 MB` mixed-precision INT8, `30.2 ms` CPU):** Lowest calibrated ECE (**`0.0033`** on `gold_test_manual`), highest OOD `client_ref` F1 (**`0.5936`** vs `0.4174` `M2` on `test_synth_ood`), halving uncalibrated `M3` wrong drafts across every holdout (`1->0` dev, `6->3` OOD, `2->1` gold).
  - **Stage 3 Semantic Bi-Encoder Reranker (`112.8 MB` INT8, `10.2 ms` CPU):** **`0.9577` Recall@1** vs `0.5352` RapidFuzz (`+42.3` pts) and **`0.9765` MRR@5** on `gold_test_manual`; ranks `CH-002` (`"100 vis BTR M6x20 inox A4."`) `CHC-06-020-A4` **#1 (`0.933` cosine)** where RapidFuzz ranked it dead last (#3).
- **Honest data disclosure:** Training data (`12,000` RFQ lines + `1,200` raw emails) is generated programmatically with zero LLM APIs (`ml/data/generator.py`); `gold_test_manual` (`200` lines + `40` raw emails) is an independent human-authored simulated B2B holdout (no proprietary customer emails or PII). See [docs/dataset-card.md](docs/dataset-card.md) and [docs/model-card.md](docs/model-card.md).

---

## 1. What Problem It Solves & Where It Applies

Inside sales teams at B2B industrial distributors (stainless-steel fasteners, MRO hardware, plumbing/HVAC fittings, electrical components, spare parts) receive messy French quote requests by email and Excel every day:

> *"Chantier Lyon 69003 : merci de chiffrer 100 vis BTR M6x20 en 316L (pas de A2), livraison avant le 18/05/2026."*
> *"Bonjour, merci de chiffrer 250 vis réf. V-17."*

Generic cloud LLMs fail quietly on these workflows (high latency, per-token costs, data privacy exposure, uncalibrated probabilities, cross-customer alias leakage, silent box rounding), while rigid v1.0 regex rules break on synonyms (`BTR`, `DIN 912`, `316L`), AZERTY typos (`tete cylindriqe`), negations (`"pas de A2"`), and email clutter.

**DevisMatch AI v2.0** pairs **self-hosted specialized AI** with **strictly deterministic commercial & financial guardrails**:

```text
Raw French Email / XLSX / Text
  │
  ├─► [Stage 1 · AI] Email Line Intent Classifier (TF-IDF + LR, 0.25 MB, ~2.2 ms/email)
  │     └─ Separates ITEM_LINE vs CONTEXT_META vs NON_ITEM_NOISE (greetings, SIRET, footers)
  │
  ├─► [Stage 2 · AI] Pluggable Extraction Ladder (CPU ONNX / CRF, zero torch in backend)
  │     ├─ M0: Frozen v1.0 Regex Baseline (0.0 MB, 0.2 ms)
  │     ├─ M1: Linear-Chain CRF + Char-ngram TF-IDF Canonicalizer (0.5 MB, 3.4 ms)
  │     ├─ M2: Custom PyTorch Char-CNN + BiLSTM-CRF + Multi-Task Heads (2.7 MB INT8, 8.4 ms)
  │     ├─ M3: Fine-Tuned camembert-base + CRF + Multi-Task Heads (146.6 MB mixed-precision INT8)
  │     └─ M4: Calibrated M3 (Temperature Scaling + per-field selective abstention tau_f)
  │
  ├─► [Deterministic Safety Core] (Zero AI Math / Zero Global Alias Leakage)
  │     ├─ Tenant-scoped alias lookup (catalog_version_id, customer_id, normalized_ref)
  │     ├─ Spec conflict & negation blocking (CONFLICT), bare "inox" guard (CLARIFY)
  │     ├─ Exact integer-cent box pricing & ceiling rounding -> buyer consent (PACK_REVIEW)
  │     └─ Optimistic locking, approver separation of duties, safe XLSX & idempotent Odoo 19 ERP
  │
  └─► [Stage 3 · AI] Contrastive Bi-Encoder Semantic Reranker (MiniLM-L12 INT8, 10.2 ms)
        └─ Reranks eligible CLARIFY candidates semantically when attributes are missing
```

---

## 2. Measured Extraction & Ranking Results (`v2.0.0-final`)

All headline metrics were measured **once** on frozen commit `0f9ea2f` (`dirty: False`, `0` external API calls). Full tables, per-slot heatmaps, confusion matrices, and downloadable Markdown/HTML reports live in [reports/published/v2.0.0-final/extraction_report.md](reports/published/v2.0.0-final/extraction_report.md) and interactively inside the web UI's **`4. AI Reports`** tab (`/reports`).

### 2.1 Sealed Independent Handwritten Holdout (`gold_test_manual`, `n = 200`)

| Model | Strict Span F1 | Slot Macro-F1 | Slot Micro-F1 | Line Exact | Inox Halluc. | Neg. Safety | Wrong Drafts | Draft Recall | ECE | p95 (ms) | Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 0.8547 | 0.8483 | 0.8855 | 0.4450 | 23.53% | 66.67% | 4 | 29.90% | 0.0172 | 0.21 | 0.0 |
| **M1 CRF** | 0.9785 | **0.9907** | 0.9925 | 0.9450 | **0.00%** | **100.00%** | **0** | **93.81%** | 0.0095 | 3.44 | 0.5 |
| **M2 BiLSTM-CRF (scratch)** | **0.9803** | 0.9878 | **0.9934** | **0.9650** | **0.00%** | **100.00%** | **0** | 92.78% | 0.0169 | 8.43 | 2.7 |
| **M3 CamemBERT-MTL** | 0.9761 | 0.9869 | 0.9921 | 0.9550 | **0.00%** | 95.24% | 2 | 91.75% | 0.0191 | 36.36 | 146.6 |
| **M4 CamemBERT Calibrated** | 0.9761 | 0.9863 | 0.9894 | 0.9200 | **0.00%** | 95.24% | 1 | 86.60% | **0.0033** | 30.17 | 146.6 |

### 2.2 Sealed Synthetic OOD Holdout (`test_synth_ood`, `n = 2,500`) & `legacy_v1_challenge` (`n = 12`)

| Model | `test_synth_ood` Span F1 | `test_synth_ood` Slot Macro-F1 | `test_synth_ood` OOD `client_ref` F1 | `test_synth_ood` Line Exact | `test_synth_ood` Wrong Drafts | `legacy_v1_challenge` Exact (12) |
|---|---:|---:|---:|---:|---:|---:|
| **M0 Regex (v1.0)** | 0.7042 | 0.6181 | 0.3831 | 0.1680 | 19 | 0.7500 (9/12) |
| **M1 CRF** | 0.9609 | 0.9216 | 0.3957 | 0.8572 | **1** | **1.0000 (12/12)** |
| **M2 BiLSTM-CRF (scratch)** | 0.9658 | 0.9215 | 0.4174 | **0.8908** | 3 | **1.0000 (12/12)** |
| **M3 CamemBERT-MTL** | **0.9680** | 0.9347 | 0.5698 | 0.8796 | 6 | **1.0000 (12/12)** |
| **M4 CamemBERT Calibrated** | **0.9680** | **0.9348** | **0.5936** | 0.8196 | 3 | **1.0000 (12/12)** |

### 2.3 Stage 1 Email Intent & Stage 3 Semantic Reranker

| Stage & Model | Split | Key Metric vs Baseline | p95 CPU Latency |
|---|---|---|---:|
| **Stage 1: `intent_tfidf_lr`** (`0.25 MB`) | `gold_test_manual` (40 emails / 274 lines) | Macro-F1 **`0.9548`** vs `0.1716` naive · `ITEM_LINE` F1 **`0.9896`** (`100%` recall) | `2.21 ms/email` |
| **Stage 1: `intent_tfidf_lr`** (`0.25 MB`) | `test_synth_ood` (250 emails / 2,498 lines) | Macro-F1 **`0.9479`** vs `0.1715` naive · `ITEM_LINE` F1 **`0.9983`** | `3.30 ms/email` |
| **Stage 3: `reranker_biencoder_v2`** (`112.8 MB` INT8) | `gold_test_manual` (71 queries) | Recall@1 **`0.9577`** vs `0.5352` RapidFuzz (`+42.3 pts`) · MRR@5 **`0.9765`** | `10.19 ms/query` |
| **Stage 3: `reranker_biencoder_v2`** (`112.8 MB` INT8) | `test_synth_ood` (500 queries) | Recall@1 **`0.9520`** vs `0.6180` RapidFuzz (`+33.4 pts`) · MRR@5 **`0.9720`** | `13.55 ms/query` |

### 2.4 Published Extraction Visuals (`gold_test_manual` & `test_synth_ood`)

| Difficulty Slice Breakdown (`gold_test_manual`) | Accuracy vs CPU Latency & Size Pareto (`gold_test_manual`) |
|---|---|
| ![Slice F1](reports/published/v2.0.0-final/assets/gold_test_manual_slice_f1.png) | ![Latency Pareto](reports/published/v2.0.0-final/assets/gold_test_manual_latency_pareto.png) |
| **Calibration Reliability Diagram (`gold_test_manual`)** | **Per-Field Canonical Slot Heatmap (`test_synth_ood`)** |
| ![Reliability](reports/published/v2.0.0-final/assets/gold_test_manual_reliability.png) | ![Per-Field Heatmap](reports/published/v2.0.0-final/assets/test_synth_ood_per_field_heatmap.png) |

---

## 3. Workbench Screens & Live AI Comparison

The React 19 + TypeScript workbench provides 4 integrated screens:
1. **`1. New Request` (`/`)** — Paste raw multi-line French emails with **Smart Email Parsing** (Stage 1 intent filtering), pick any local model (`M0`–`M4`), or upload validated `.xlsx` sheets.
2. **`2. Line Review` (`/rfqs/:id`)** — Inspect verbatim color-coded evidence spans with calibrated confidence badges (`NEGATED_ATTR` strikethrough, `MATERIAL_AMBIG` amber highlight), review conflicts/pack rounding, log human overrides, and export per-RFQ extraction reports (`CSV`/`JSON`).
3. **`3. Quote & Export` (`/quotes/:id`)** — Separation-of-duties approval (`sales` vs `approver`), safe French `.xlsx` quote export, and idempotent ERP export ledger (mock or Odoo 19 Community sandbox).
4. **`4. AI Reports` (`/reports`)** — Interactive extraction evaluation dashboard displaying published benchmark tables, difficulty slice heatmaps, PNG charts, downloadable `.md`/`.html` reports, loaded model bundle registry (SHA-256 + latency), and a **Live Side-by-Side Model Comparison Playground** (`POST /extract/compare`) across `M0`–`M4`.

| Whole-box pack review (`PACK_REVIEW`) | Alias specification conflict (`CONFLICT`) | Approved quote & ERP ledger |
|---|---|---|
| ![Pack review](demo/01-pack-review.png) | ![Conflict](demo/02-conflict.png) | ![Quote and ERP](demo/03-quote-and-erp.png) |

---

## 4. 100% Offline Quickstart (Zero API Keys Required)

**Prerequisites:** Docker Desktop (Compose v2). For local ML training/tests: Python 3.11+ and Node.js 22+.

```powershell
# 1. Copy environment template (no API keys needed!)
Copy-Item .env.example .env

# 2. Verify local self-hosted model bundles (or download a release archive with SHA-256)
python scripts/download_models.py --verify-only

# 3. Start PostgreSQL 16, FastAPI CPU backend (port 8000), and React/Nginx UI (port 5173)
docker compose up -d --build

# 4. Run Alembic migrations (6 migrations, 14 tables) and ingest catalog v1 (120 SKUs)
docker compose exec api alembic upgrade head
docker compose exec api python -m app.catalog.ingest --data-dir /data/catalog
# Optional larger catalog v2 (378 SKUs, 4 customers, 24 aliases):
# docker compose exec api python -m app.catalog.ingest --data-dir /data/catalog_v2

# 5. Smoke-check health, loaded AI models, and V-17 multi-tenant demo
Invoke-RestMethod http://localhost:8000/health
Invoke-RestMethod http://localhost:8000/models
docker compose exec api python -m app.matching.demo_v17 --all
```

Open **http://localhost:5173** and visit **`4. AI Reports`** to explore the `v2.0.0-final` extraction reports and compare `M0`–`M4` side-by-side live!

---

## 5. Reproducing the ML Pipeline (`ml/`) & Active-Learning Feedback Loop

Training dependencies (`torch`, `transformers`, `onnx`) live strictly inside `ml/` — **never** installed in `backend/` or Docker runtime containers.

```powershell
# 1. Create isolated ML environment (GPU or CPU)
python -m venv ml/.venv
.\ml\.venv\Scripts\pip.exe install -e "ml[train,dev]"

# 2. Generate zero-LLM datasets (12k train / 2k dev / 2.5k OOD test + raw emails)
$env:PYTHONPATH = "."
.\ml\.venv\Scripts\python.exe -m ml.data.split_and_validate --config ml/configs/data_gen.yaml

# 3. Train Stage 1 Email Intent + M1 CRF + M2 BiLSTM-CRF (scratch) + M3/M4 CamemBERT-MTL + Stage 3 Reranker
.\ml\.venv\Scripts\python.exe -m ml.models.line_intent --config ml/configs/intent_tfidf.yaml
.\ml\.venv\Scripts\python.exe -m ml.models.m1_crf --config ml/configs/m1_crf.yaml
.\ml\.venv\Scripts\python.exe -m ml.training.train_ner --config ml/configs/m2_bilstm_crf.yaml
.\ml\.venv\Scripts\python.exe -m ml.training.calibrate --bundle-dir artifacts/models/m2_bilstm_crf_v2
.\ml\.venv\Scripts\python.exe -m ml.training.train_ner --config ml/configs/m3_camembert_mtl.yaml
.\ml\.venv\Scripts\python.exe -m ml.training.calibrate --bundle-dir artifacts/models/m3_camembert_mtl_v2
.\ml\.venv\Scripts\python.exe -m ml.models.reranker --config ml/configs/reranker_biencoder.yaml

# 4. Run full extraction & ranking evaluation suite
.\ml\.venv\Scripts\python.exe -m ml.eval.run_benchmark --run-id local-dev --models m0_regex m1_crf m2_bilstm_crf m3_camembert_mtl m4_camembert_calibrated --splits dev_synth legacy_v1_dev legacy_v1_challenge

# 5. Active-learning loop: export human review overrides from DB for next training cycle
.\ml\.venv\Scripts\python.exe -m ml.data.export_feedback --database-url "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
```

Cloud GPU users can run the exact same training pipeline in [ml/notebooks/train_colab.ipynb](ml/notebooks/train_colab.ipynb) (Colab/Kaggle T4).

### Local Lint, Backend/ML Tests & Frontend Build
```powershell
cd backend
.\.venv\Scripts\ruff.exe check app tests alembic ../scripts ../evaluation ../ml
.\.venv\Scripts\pytest.exe -q              # 156 tests (isolation, migrations, pricing, live ONNX AI bundles)
cd ..
.\ml\.venv\Scripts\pytest.exe -q ml/tests  # 45 tests (BIOES schema, data leakage, PyTorch/NumPy CRF parity)
cd frontend && npm ci && npm run build
```

---

## 6. Optional Local Odoo 19 Community Sandbox (`Q18`)

Odoo 19 runs inside an optional Compose profile (`odoo`) so the default stack stays lightweight and offline:

```powershell
docker compose --profile odoo run --rm -T odoo -d odoo_sandbox -i sale_management --without-demo=all --stop-after-init
docker compose --profile odoo up -d --wait odoo
.\backend\.venv\Scripts\python.exe scripts/setup_odoo_sandbox.py
.\backend\.venv\Scripts\python.exe scripts/verify_odoo_q18.py --database-url "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
```

---

## 7. Repository Structure

- `ml/` — Isolated ML package (`schema.py`, `postprocess.py`, zero-LLM data generator & email composer, sealed `gold_test_manual`, `M1`–`M4` + Stage 1/3 models, ONNX mixed-precision export, calibration, evaluation & plotting harness, Colab notebook)
- `backend/` — Lightweight CPU-only FastAPI backend (`onnxruntime` + `tokenizers` + `python-crfsuite`; zero `torch`/`transformers`/LLM SDKs), Alembic (`6` migrations, `14` tables), deterministic matching/pricing/approvals/ERP adapters
- `frontend/` — React 19 + TypeScript workbench (**New Request**, **Line Review**, **Quote & Export**, **AI Reports**)
- `reports/published/v2.0.0-final/` — Sanitized committed extraction report (`summary.json`, `.md`, `.html`, `reranker_eval.json`, 36 PNG charts) served directly by `/reports/benchmarks`
- `data/catalog/` & `data/catalog_v2/` — Catalog v1 (`120` SKUs) and optional Catalog v2 (`378` SKUs, built via `scripts/build_catalog_v2.py`)
- `scripts/` — Model SHA-256 verifier/downloader (`download_models.py`), catalog v2 builder, acceptance checks (`Q01`–`Q18`)

---

## 8. Known Limitations

- **Synthetic / simulated corpus:** Training splits are generated programmatically (`0` LLM APIs) and `gold_test_manual` consists of simulated human-authored French RFQs; production deployment requires fine-tuning on anonymized real distributor emails via `export_feedback.py`.
- **OOD calibration shift:** Calibration halved `M3`'s wrong drafts across holdouts (`6->3` OOD, `2->1` gold), but dev-fitted thresholds cannot guarantee `0` wrong drafts under arbitrary unseen shifts without human review.
- **Scope exclusions:** No PDF/OCR ingestion, email IMAP auto-sync, live inventory, contract discounts, VAT/shipping, multi-currency, automated email dispatch, or production SSO/JWT auth (demo role headers are used locally).

## 9. Documentation Index

- [docs/model-card.md](docs/model-card.md) — Full Model Card (architectures, mixed-precision quantization ablation, calibration, one-shot metrics, model selection guide)
- [docs/dataset-card.md](docs/dataset-card.md) — Dataset Card (zero-LLM synthesis, SHA-256 splits, 9 slices, anti-leakage controls, honest disclosure)
- [docs/case-study.md](docs/case-study.md) — Engineering & Portfolio Case Study (v1.0 -> v2.0 Pure-AI evolution & measured findings)
- [docs/adr/001-replace-gemini.md](docs/adr/001-replace-gemini.md) — ADR 001: Replacing Cloud Gemini API with Self-Hosted CPU ONNX Models
- [reports/published/v2.0.0-final/extraction_report.md](reports/published/v2.0.0-final/extraction_report.md) — Complete auto-generated 6-split extraction report
- [docs/api-contract.md](docs/api-contract.md) · [docs/data-contract.md](docs/data-contract.md) · [docs/decision-policy.md](docs/decision-policy.md) · [docs/review-flow.md](docs/review-flow.md)
