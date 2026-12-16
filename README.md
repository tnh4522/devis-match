# DevisMatch

French RFQ-to-ERP-SKU matching and quote approval prototype (synthetic data, offline-first MVP).

> **Status:** Week 1 — Foundation and data (S01–S06).  
> **ERP mode:** `ERP_MODE=mock` by default (Odoo 19 sandbox not yet provisioned).  
> **AI mode:** `AI_MODE=off` by default (no external API keys required).

## Quickstart (Week 1)

### 1. Prepare split CSV datasets (already generated in `data/` and `evaluation/`)

```powershell
# Re-generate CSVs from data-prep/DevisMatch-Data-Kit.xlsx (never mounted into API)
.\backend\.venv\Scripts\python.exe scripts/prepare_data.py
```

### 2. Run PostgreSQL & API with Docker Compose

```powershell
Copy-Item .env.example .env
docker compose up -d --build
docker compose exec api alembic upgrade head
docker compose exec api python -m app.catalog.ingest --data-dir /data/catalog
docker compose exec api python -m app.matching.demo_v17 --all
Invoke-RestMethod http://localhost:8000/health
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

## Documentation

- [docs/scope.md](docs/scope.md) — MVP scope, field groups, and ERP branch decision
- [docs/example-cases.md](docs/example-cases.md) — Manual calculations for DM-001, 002, 003, 005, 007, 009
- [docs/review-flow.md](docs/review-flow.md) — Wireframes and allowed actions per status
- [docs/decision-policy.md](docs/decision-policy.md) — 5 decision routes, fail-closed pricing, blocking rules
- [docs/evaluation.md](docs/evaluation.md) — Wrong-draft definition and scoring metrics
- [docs/data-contract.md](docs/data-contract.md) — Isolation boundary, CSV contracts, and DB schema
