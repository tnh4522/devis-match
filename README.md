# DevisMatch · French RFQ-to-Quote Automation for Industrial Distributors

> Built a French RFQ workflow that maps customer-specific references to ERP products, flags conflicting specifications, and routes full-box quantity changes for approval before quote export. Measured once on the 20-row blind synthetic holdout (`config_b`, offline): **0 wrong drafts**, **7/7 eligible drafts**, and **20/20 exact row matches** (12/12 Top-1 SKU and standalone arithmetic).

- **Synthetic data only:** All 2 customers, 120 SKUs, 12 customer aliases, and 60 RFQs (40 `dev`, 20 `test`) plus 12 `challenge` rows are synthetic (EUR excluding tax / HT).
- **Offline-first MVP default:** `DEFAULT_MATCH_CONFIG=config_b`, `AI_MODE=off`, `ERP_MODE=mock` — zero external API keys required to run the full workflow, tests, Excel export, or score replay.
- **ERP integration scope:** ERP integration is tested against a local mock adapter (`ERP_MODE=mock`, default) **and** verified (`Q18`, P1) against a local Docker `odoo:19` Community sandbox via Odoo 19's External JSON-2 API (`ERP_MODE=odoo`, draft quotations only — never confirmed or emailed).
- **Demo storyboard & artifacts:** See [demo/demo-script-90s.md](demo/demo-script-90s.md), sample French Excel quote [demo/quote-sample-nord.xlsx](demo/quote-sample-nord.xlsx), and screenshots below (video recording ready to follow the 90-second script).

---

## 1. The Business Problem (`V-17` Example)

> *"Deux clients demandent 250 vis V-17. Pourquoi l’un reçoit-il un devis de 45 € et l’autre une demande de confirmation ?"*

Input sent verbatim by both buyers: **`Bonjour, merci de chiffrer 250 vis réf. V-17.`**

| Case | Customer | Resolved SKU | Pack math | Route & total (EUR HT) |
|---|---|---|---|---|
| `DM-001` | **Atelier Nord** | `CHC-06-020-A2` | 3 × 100 = 300 pcs (`+50` extra) | `PACK_REVIEW` — **36.00 EUR** (awaits buyer consent) |
| `DM-002` | **Atelier Sud** | `CHC-06-020-A4` | 5 × 50 = 250 pcs (`0` extra) | `DRAFT` — **45.00 EUR** (ready for approval) |
| `DM-003` | **Atelier Nord** *(+ `en inox A4`)* | `null` | `null` | `CONFLICT` — `A4` contradicts Nord's `A2` alias |
| `DM-004` | **Atelier Sud** *(+ `en inox A4`)* | `CHC-06-020-A4` | 5 × 50 = 250 pcs (`0` extra) | `DRAFT` — **45.00 EUR** (matches Sud's `A4` alias) |

---

## 2. Workbench Screenshots (English UI, French Domain Data)

| Whole-box pack review (`PACK_REVIEW`) | Alias specification conflict (`CONFLICT`) | Approved 2-line quote & ERP ledger |
|---|---|---|
| ![Pack review](demo/01-pack-review.png) | ![Conflict](demo/02-conflict.png) | ![Quote and ERP](demo/03-quote-and-erp.png) |

---

## 3. Measured Evaluation Results (Synthetic Data)

Full methodology, `challenge` breakdown, and caveats are documented in [docs/ai-decision.md](docs/ai-decision.md) and [docs/test-evaluation.md](docs/test-evaluation.md).

| Config | Split | Wrong drafts | Correct / eligible drafts | Exact row match | Top-1 SKU | Real AI calls | p95 (ms) | Est. API cost |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `baseline_a` (`2.0.0`) | `dev` (40) | **0** | 16/16 | 40/40 | 24/24 | 0 | 77.8 *(ASGI)* | `$0` |
| `config_b` (`3.0.0`) | `dev` (40) | **0** | 16/16 | 40/40 | 24/24 | 0 | 80.0 *(ASGI)* | `$0` |
| `config_c` (`3.0.0`, live Gemini) | `dev` (40) | **0** | 16/16 | 40/40 | 24/24 | 0 | 151.3 *(ASGI)* | `$0.00` |
| **Locked `config_b` (`3.0.0`)** | **`test` (20)** | **0** | **7/7** | **20/20** | **12/12** | **0** | **178.4 *(HTTP)*** | **`$0`** |

*Note:* The 20-row blind `test` split (`DM-041`..`DM-060`) was executed once against frozen commit `74a0ae5` (`dirty: False`, live HTTP + PostgreSQL 16) with standalone arithmetic `12/12`. Because `n = 20` is small and synthetic, this does not guarantee equivalent accuracy on noisy real-world emails without fresh anonymized evaluation data.

---

## 4. Offline Quickstart (No API Keys Required)

**Prerequisites:** Docker Desktop (with Compose v2). For local tests/scripts: Python 3.12+ and Node.js 22+.

```powershell
# 1. Copy non-secret environment template
Copy-Item .env.example .env

# 2. Start PostgreSQL 16, FastAPI backend (port 8000), and React/Nginx UI (port 5173)
docker compose up -d --build

# 3. Run Alembic migrations (5 migrations, 14 tables) and ingest catalog v1 (120 SKUs, 12 aliases)
docker compose exec api alembic upgrade head
docker compose exec api python -m app.catalog.ingest --data-dir /data/catalog

# 4. Smoke-check health & V-17 demo
Invoke-RestMethod http://localhost:8000/health
docker compose exec api python -m app.matching.demo_v17 --all
```

Open **http://localhost:5173** in your browser. Use the top-bar **Demo role** selector (`Sales · alice.sales`, `Sales · claire.sales`, `Approver · bob.approver`) to test separation of duties across approvals (`approver` cannot self-approve, enforced by the backend via `X-Actor-Id` and `X-Actor-Role`).

---

## 5. Local Development, Tests & Reproducible Scoring

### Backend setup, lint & pytest
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\pip.exe install -e ".[dev]"
.\.venv\Scripts\ruff.exe check app tests alembic ../scripts ../evaluation

# Run against local SQLite:
.\.venv\Scripts\pytest.exe -q

# Or run against PostgreSQL 16 (requires `docker compose up -d db`):
$env:TEST_DATABASE_URL = "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
.\.venv\Scripts\pytest.exe -q
```

### Frontend & Playwright E2E
```powershell
cd frontend
npm ci
npm run build
npm run dev   # optional HMR dev server on http://127.0.0.1:5173 (proxies /api -> 127.0.0.1:8000)

# Against the running stack on http://127.0.0.1:5173:
npx playwright install chromium
npm run test:e2e
```

### Re-score saved blind test predictions offline (no re-run)
```powershell
.\backend\.venv\Scripts\python.exe evaluation/score.py `
  --split test `
  --predictions evaluation/runs/locked-config-b-test.jsonl `
  --report-prefix evaluation/reports/locked-config-b-test
```

### Run acceptance verification scripts (`Q01`–`Q17`)
```powershell
$pg = "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
.\backend\.venv\Scripts\python.exe scripts/verify_week1.py --database-url $pg
.\backend\.venv\Scripts\python.exe scripts/verify_week2.py --base-url http://localhost:8000
.\backend\.venv\Scripts\python.exe scripts/verify_week3.py --database-url $pg
.\backend\.venv\Scripts\python.exe scripts/verify_week4.py --database-url $pg
.\backend\.venv\Scripts\python.exe scripts/verify_week5.py --database-url $pg
.\backend\.venv\Scripts\python.exe scripts/verify_week6.py q17 `
  --predictions evaluation/runs/locked-config-b-test.jsonl `
  --reference-report evaluation/reports/locked-config-b-test-report.json `
  --pg-admin-url $pg
```

---

## 6. Optional External Integrations

### Local Odoo 19 Community Sandbox (`Q18`, P1)
Odoo 19 runs inside an optional Compose profile (`odoo`) so the default stack stays lightweight and offline:

```powershell
# Start dedicated odoo-db + odoo:19 (port 8069) and initialize sale_management
docker compose --profile odoo run --rm -T odoo -d odoo_sandbox -i sale_management --without-demo=all --stop-after-init
docker compose --profile odoo up -d --wait odoo

# Seed EUR currency, Box of 50 / Box of 100 UoMs, 2 customers, 120 SKUs, and generate API key into gitignored .env.odoo
.\backend\.venv\Scripts\python.exe scripts/setup_odoo_sandbox.py

# Verify Q18 (creates draft quotation only, verifies read-back & replay)
.\backend\.venv\Scripts\python.exe scripts/verify_odoo_q18.py --database-url "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
```

*Idempotency note:* Standard Odoo 19 `sale.order.client_order_ref` does not enforce a server-side `UNIQUE` constraint without a custom module. DevisMatch creates `sale.order` + inline `order_line` records in one atomic JSON-2 call and enforces uniqueness locally via `erp_exports` plus `POST /erp-exports/{id}/reconcile`.

### Optional Gemini Extraction Assist (`config_c`)
Disabled by default (`AI_MODE=off`). To run opt-in extraction on difficult French lines, set `AI_MODE=gemini` and a single `GEMINI_API_KEY` in `.env` (no key rotation). Gemini can only propose structured fields backed by verbatim quotes; customer scoping, SKU selection, pricing, and approval remain strictly deterministic.

---

## 7. Repository Structure

- `backend/app/catalog/` — versioned catalog/alias ingestion (`source_hash` idempotency, transactional rollback)
- `backend/app/intake/` — RFQ splitting, strict XLSX intake validation (`line_no`, `request_fr`), analysis orchestration
- `backend/app/extraction/` — French normalization with span back-mapping, regex rules, gated/verified Gemini extractor
- `backend/app/matching/` — integer-cent box pricing, hard-constraint filtering, post-filter RapidFuzz ranking, French questions
- `backend/app/quotes/` — overrides, pack consents, append-only `review_events`, immutable snapshots, optimistic locking, safe XLSX export
- `backend/app/integrations/` — shared `ErpAdapter` contract, DB-backed `MockErpAdapter`, `OdooErpAdapter` (External JSON-2), idempotent ledger & reconciliation
- `frontend/` — React 19 + TypeScript workbench (Vite + Nginx) and Playwright E2E suite (`frontend/e2e/`)
- `data/catalog/` — split runtime catalog CSVs (only directory mounted read-only into `api`)
- `evaluation/` — independent runner (`run_eval.py`), offline scorer (`score.py`), `challenge/` (12 rows), locked config, raw runs & reports
- `evidence/Q01`–`Q18/` — machine-readable JSON, Markdown summaries, sample XLSX, and UI screenshots
- `demo/` — 90-second demo storyboard, sample French XLSX quote, and verified UI screenshots

---

## 8. Known Limitations (MVP Scope)

- Synthetic data only (`n = 20` blind test); production rollout requires anonymized real RFQs and customer/template/time-split evaluation.
- No PDF/OCR parsing, email inbox auto-sync, live inventory checks, contract discounts, VAT/shipping, multi-currency, automated buyer emails, or order confirmation.
- Demo identity headers (`X-Actor-Id`, `X-Actor-Role`) enforce separation of duties for prototype demonstration; production requires SSO/JWT authentication.
- Standard Odoo 19 does not enforce a database-level unique index on `sale.order.client_order_ref` without a custom Odoo addon.

## 9. Documentation

- [docs/case-study.md](docs/case-study.md) — Portfolio case study (3 failure modes, architecture, measured results)
- [docs/test-evaluation.md](docs/test-evaluation.md) — Final S32–S33 blind holdout report & deviation analysis
- [docs/release-checklist.md](docs/release-checklist.md) — Complete `Q01`–`Q18` release audit and `v1.0.0` decision
- [docs/ai-decision.md](docs/ai-decision.md) — A/B/C comparison, `challenge` results, and locked MVP config
- [docs/api-contract.md](docs/api-contract.md) — HTTP endpoints and JSON schemas (Weeks 1–6)
- [docs/data-contract.md](docs/data-contract.md) — Isolation boundary, CSV contracts, and Alembic schema
- [docs/scope.md](docs/scope.md) · [docs/decision-policy.md](docs/decision-policy.md) · [docs/review-flow.md](docs/review-flow.md) · [docs/example-cases.md](docs/example-cases.md) · [docs/evaluation.md](docs/evaluation.md)
