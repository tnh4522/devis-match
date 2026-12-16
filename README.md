# DevisMatch

French RFQ-to-ERP-SKU matching and quote approval prototype (synthetic data, offline-first MVP).

> **Status:** Week 5 — React + TypeScript workbench (English UI), strict XLSX RFQ intake, idempotent mock ERP export & reconciliation, and Playwright E2E tests (S25–S30). Locked offline MVP config: `config_b` (`AI_MODE=off`, `ERP_MODE=mock`).  
> **ERP mode:** ERP integration tested against a mock adapter (`ERP_MODE=mock`; Odoo 19 sandbox not yet provisioned).  
> **AI mode:** `AI_MODE=off` by default (no external API keys required).

## Quickstart (Week 1)

### 1. Prepare split CSV datasets (already generated in `data/` and `evaluation/`)

```powershell
# Re-generate CSVs from data-prep/DevisMatch-Data-Kit.xlsx (never mounted into API)
.\backend\.venv\Scripts\python.exe scripts/prepare_data.py
```

### 2. Run PostgreSQL, API & Web UI with Docker Compose

```powershell
Copy-Item .env.example .env
docker compose up -d --build
docker compose exec api alembic upgrade head
docker compose exec api python -m app.catalog.ingest --data-dir /data/catalog
docker compose exec api python -m app.matching.demo_v17 --all
Invoke-RestMethod http://localhost:8000/health
# Open the React workbench at http://localhost:5173
```

### 3. Run backend tests & lint locally

```powershell
cd backend
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\pytest.exe -v

# To run tests directly against PostgreSQL (requires Docker Compose `db` running):
$env:TEST_DATABASE_URL = "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
.\.venv\Scripts\pytest.exe -v
```

### 4. Week 1 clean verification (Q01–Q02)

```powershell
.\backend\.venv\Scripts\python.exe scripts/verify_week1.py
# Or against PostgreSQL:
.\backend\.venv\Scripts\python.exe scripts/verify_week1.py --database-url "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
```

### 5. Week 2 Baseline A evaluation & verification (Q03–Q07)

```powershell
# Run Baseline A on the 40 dev RFQs via live API (sends only customer_id + request_fr)
.\backend\.venv\Scripts\python.exe evaluation/run_eval.py --split dev --base-url http://localhost:8000
# Score independently against expected_dev.csv (includes standalone 24-row arithmetic check)
.\backend\.venv\Scripts\python.exe evaluation/score.py --split dev --predictions evaluation/runs/baseline-dev.jsonl --report-prefix evaluation/reports/baseline-dev
# Generate Q03–Q07 evidence
.\backend\.venv\Scripts\python.exe scripts/verify_week2.py --base-url http://localhost:8000
```

### 6. Week 4 review, quote snapshot & verification (Q10–Q13)

```powershell
# Generate Q10–Q13 evidence and sample quote XLSX against PostgreSQL 16
.\backend\.venv\Scripts\python.exe scripts/verify_week4.py --database-url "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
```

### 7. Week 5 frontend, Playwright E2E & ERP verification (Q14–Q15)

```powershell
# Local frontend dev server (proxies /api -> http://127.0.0.1:8000)
cd frontend
npm ci
npm run build
npm run dev

# End-to-end Playwright suite (against running Docker/dev stack on http://127.0.0.1:5173)
npx playwright install chromium
npm run test:e2e

# Generate Q14–Q15 evidence against PostgreSQL 16
cd ..
.\backend\.venv\Scripts\python.exe scripts/verify_week5.py --database-url "postgresql+psycopg://devismatch:devismatch_local@localhost:5432/devismatch"
```

## Documentation

- [docs/scope.md](docs/scope.md) — MVP scope, field groups, and ERP branch decision
- [docs/example-cases.md](docs/example-cases.md) — Manual calculations for DM-001, 002, 003, 005, 007, 009
- [docs/review-flow.md](docs/review-flow.md) — Wireframes and allowed actions per status
- [docs/decision-policy.md](docs/decision-policy.md) — 5 decision routes, fail-closed pricing, blocking rules
- [docs/evaluation.md](docs/evaluation.md) — Wrong-draft definition and scoring metrics
- [docs/data-contract.md](docs/data-contract.md) — Isolation boundary, CSV contracts, and DB schema
- [docs/api-contract.md](docs/api-contract.md) — HTTP endpoints and JSON schemas (Weeks 1–5)
- [docs/ai-decision.md](docs/ai-decision.md) — A/B/C experiment results, failure examples, and locked MVP config
