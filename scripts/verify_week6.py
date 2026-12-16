"""Generate Week 6 acceptance evidence Q16 (blind test) and Q17 (offline reproducibility).

Usage:
    # Write Q16 from an already-scored locked test report (does NOT re-run test!):
    python scripts/verify_week6.py q16 --report evaluation/reports/locked-config-b-test-report.json

    # Run Q17 clean-DB offline reproducibility check (no API keys required):
    python scripts/verify_week6.py q17 \
        --predictions evaluation/runs/locked-config-b-test.jsonl \
        --reference-report evaluation/reports/locked-config-b-test-report.json
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
EVIDENCE_DIR = REPO_ROOT / "evidence"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT / "evaluation") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "evaluation"))


def _git_info() -> dict[str, Any]:
    commit = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
    ).strip()
    dirty = bool(
        subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=REPO_ROOT, text=True
        ).strip()
    )
    return {"commit": commit, "dirty": dirty}


def _run_q16(report_path: Path) -> int:
    data = json.loads(report_path.read_text(encoding="utf-8"))
    meta = data.get("meta") or {}
    m = data["metrics"]
    ar = data["arithmetic_check"]

    passed = (
        data["total"] == 20
        and data["unique_ids"] == 20
        and m["wrong_drafts"] == 0
        and m["eligible_drafts"] == 7
        and m["correct_drafts"] >= 6
        and ar["checked"] == 12
        and ar["passed"] == 12
    )
    out_dir = EVIDENCE_DIR / "Q16"
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "case": "Q16",
        "priority": "P0",
        "passed": passed,
        "recorded_at_utc": datetime.now(UTC).isoformat(),
        "source_report": str(report_path.resolve().relative_to(REPO_ROOT)),
        "meta": meta,
        "total": data["total"],
        "unique_ids": data["unique_ids"],
        "technical_errors": data["technical_errors"],
        "metrics": m,
        "arithmetic_check": ar,
        "route_counts": data["route_counts"],
        "errors_count": len(data.get("errors") or []),
        "wrong_draft_ids": [e["rfq_id"] for e in (data.get("errors") or []) if e["is_wrong_draft"]],
        "note": "Primary one-shot blind holdout run on 20 synthetic test RFQs (DM-041..DM-060).",
    }
    (out_dir / "result.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    git_meta = meta.get("git") or {}
    prec_str = (
        f"{m['correct_drafts']}/{m['predicted_drafts']}"
        if m["predicted_drafts"] > 0
        else "undefined (0 predicted)"
    )
    lines = [
        "# Acceptance Evidence Q16 · One-shot independent blind test evaluation",
        "",
        f"- **Result:** {'PASSED' if passed else 'FAILED'}",
        f"- **Run timestamp (UTC):** `{meta.get('timestamp_utc')}`",
        f"- **Git commit:** `{git_meta.get('commit')}` (dirty: `{git_meta.get('dirty')}`)",
        f"- **Locked config:** `{meta.get('config_name')}` (`{meta.get('config_version')}`), "
        f"`ai_mode={meta.get('ai_mode')}`, catalog `{meta.get('catalog_version')}`",
        f"- **Transport:** `{meta.get('transport_mode')}` · "
        f"Real AI calls: `{meta.get('real_ai_calls')}`",
        f"- **Latency:** p50 = `{meta.get('latency_ms_p50')}` ms · "
        f"p95 = `{meta.get('latency_ms_p95')}` ms",
        "",
        "## Summary (20 Synthetic Blind Holdout RFQs · `DM-041`..`DM-060`)",
        f"- ID coverage: `{data['unique_ids']}/{data['total']}` unique IDs "
        f"(technical errors: `{data['technical_errors']}`).",
        f"- **Wrong drafts:** **`{m['wrong_drafts']}`** (release target: `0`).",
        f"- Draft precision: `{prec_str}`.",
        f"- Correct / eligible drafts: `{m['correct_drafts']}/{m['eligible_drafts']}` "
        "(target: `>= 6/7`).",
        f"- Draft rate: `{m['predicted_drafts']}/{data['total']}`.",
        f"- Exact row match (all 5 fields): `{m['exact_matches']}/{data['total']}`.",
        f"- Top-1 SKU accuracy: `{m['top1_sku_matches']}/{m['priced_rows']}` · "
        f"Recall@5: `{m['recall_at_5_matches']}/{m['priced_rows']}`.",
        f"- Standalone arithmetic check: `{ar['passed']}/{ar['checked']}`.",
        f"- Raw predictions: `{meta.get('output_jsonl')}`.",
        "",
        "Full JSON details are stored in `result.json` and the independent scorer report.",
    ]
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"Q16": passed, "wrong_drafts": m["wrong_drafts"]}, indent=2))
    return 0 if passed else 1


def _run_q17(predictions_path: Path, reference_report_path: Path, pg_admin_url: str | None) -> int:
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from pydantic import SecretStr
    from score import load_catalog_lookup, load_expected, load_predictions, score_predictions
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from app.catalog.ingest import ingest_catalog
    from app.core.config import Settings
    from app.db.session import build_engine, build_session_factory, get_db
    from app.main import create_app

    git_state = _git_info()
    # Explicitly clear any API key env vars inside this process context for the offline check.
    saved_env = {k: os.environ.pop(k) for k in list(os.environ) if "GEMINI" in k or "ODOO" in k}
    os.environ["AI_MODE"] = "off"
    os.environ["ERP_MODE"] = "mock"

    sales = {"X-Actor-Id": "alice.sales", "X-Actor-Role": "sales"}
    approver = {"X-Actor-Id": "bob.approver", "X-Actor-Role": "approver"}

    db_url = ""
    db_dialect = "sqlite"
    temp_pg_db: str | None = None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1. Fresh local git clone (no untracked files, no .env, no .env.odoo).
            clone_dir = tmp_path / "fresh_clone"
            subprocess.run(
                ["git", "clone", "--quiet", "--no-hardlinks", str(REPO_ROOT), str(clone_dir)],
                check=True,
            )
            has_env_in_clone = (clone_dir / ".env").exists() or (clone_dir / ".env.odoo").exists()
            clone_catalog_dir = clone_dir / "data" / "catalog"
            clone_alembic_dir = clone_dir / "backend" / "alembic"
            clone_alembic_ini = clone_dir / "backend" / "alembic.ini"

            # 2. Clean database (isolated PostgreSQL DB if admin URL provided, else clean SQLite).
            if pg_admin_url:
                temp_pg_db = "devismatch_q17_repro"
                admin_engine = create_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
                with admin_engine.connect() as conn:
                    conn.execute(text(f"DROP DATABASE IF EXISTS {temp_pg_db} WITH (FORCE)"))
                    conn.execute(text(f"CREATE DATABASE {temp_pg_db}"))
                admin_engine.dispose()
                db_url = pg_admin_url.rsplit("/", 1)[0] + f"/{temp_pg_db}"
                db_dialect = "postgresql"
            else:
                db_url = f"sqlite:///{(tmp_path / 'q17_clean.sqlite3').as_posix()}"
                db_dialect = "sqlite"

            cfg = Config(str(clone_alembic_ini))
            cfg.set_main_option("script_location", str(clone_alembic_dir))
            cfg.set_main_option("sqlalchemy.url", db_url)
            command.upgrade(cfg, "head")

            engine = build_engine(db_url)
            factory = build_session_factory(engine)
            ingest_res = ingest_catalog(factory, clone_catalog_dir)

            app = create_app(
                settings=Settings(
                    _env_file=None,
                    app_env="repro",
                    database_url=db_url,
                    default_match_config="config_b",
                    ai_mode="off",
                    erp_mode="mock",
                    gemini_api_key=SecretStr(""),
                    gemini_api_key_1=SecretStr(""),
                    odoo_url="",
                    odoo_api_key=SecretStr(""),
                )
            )

            def _override_db() -> Generator[Session, None, None]:
                s = factory()
                try:
                    yield s
                finally:
                    s.close()

            app.dependency_overrides[get_db] = _override_db

            with TestClient(app) as client:
                # 3. Reproduce V-17 dual-customer + A4 conflict offline.
                v17 = "Bonjour, merci de chiffrer 250 vis réf. V-17."
                r_n = client.post(
                    "/rfqs", json={"customer_id": "cust_atelier_nord", "lines": [v17]}
                )
                d_n = client.post(f"/rfqs/{r_n.json()['id']}/analyze").json()["decisions"][0]
                r_s = client.post("/rfqs", json={"customer_id": "cust_atelier_sud", "lines": [v17]})
                d_s = client.post(f"/rfqs/{r_s.json()['id']}/analyze").json()["decisions"][0]

                # 4. Reproduce 2-line 60 EUR quote XLSX + mock ERP draft offline.
                r_q = client.post(
                    "/rfqs",
                    json={
                        "customer_id": "cust_atelier_nord",
                        "lines": [v17, "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2."],
                    },
                ).json()
                client.post(f"/rfqs/{r_q['id']}/analyze")
                client.post(
                    f"/lines/{r_q['lines'][0]['id']}/pack-consents",
                    json={
                        "expected_version": 1,
                        "accepted": True,
                        "consented_qty": 300,
                        "consent_source": "Offline repro",
                        "reason": "Accepted 300 pcs.",
                    },
                    headers=sales,
                )
                q = client.post(
                    f"/rfqs/{r_q['id']}/quotes", json={"expected_version": 2}, headers=sales
                ).json()
                client.post(
                    f"/quotes/{q['id']}/approve",
                    json={"expected_version": 2, "reason": "Offline repro approval."},
                    headers=approver,
                )
                xlsx = client.get(f"/quotes/{q['id']}/xlsx", headers=sales)
                wb = load_workbook(io.BytesIO(xlsx.content), data_only=True)
                xlsx_total = Decimal(str(wb["Devis"].cell(row=12, column=7).value))
                erp = client.post(f"/quotes/{q['id']}/erp-exports", headers=sales)

            engine.dispose()

            # 5. Re-score the saved locked test predictions from the fresh clone offline.
            clone_preds = clone_dir / predictions_path.resolve().relative_to(REPO_ROOT)
            clone_ref = clone_dir / reference_report_path.resolve().relative_to(REPO_ROOT)
            ref_metrics = json.loads(clone_ref.read_text(encoding="utf-8"))["metrics"]
            rescored = score_predictions(
                expected=load_expected(clone_dir / "evaluation/ground_truth/expected_test.csv"),
                predictions=load_predictions(clone_preds),
                catalog_lookup=load_catalog_lookup(clone_catalog_dir / "catalog.csv"),
            )
            metrics_match = rescored["metrics"] == ref_metrics
    finally:
        if temp_pg_db and pg_admin_url:
            admin_engine = create_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
            with admin_engine.connect() as conn:
                conn.execute(text(f"DROP DATABASE IF EXISTS {temp_pg_db} WITH (FORCE)"))
            admin_engine.dispose()
        for k, v in saved_env.items():
            os.environ[k] = v

    passed = (
        not has_env_in_clone
        and ingest_res.status == "SUCCEEDED"
        and ingest_res.products_count == 120
        and ingest_res.aliases_count == 12
        and (d_n["route"], d_n["sku"], d_n["total_cents"]) == ("PACK_REVIEW", "CHC-06-020-A2", 3600)
        and (d_s["route"], d_s["sku"], d_s["total_cents"]) == ("DRAFT", "CHC-06-020-A4", 4500)
        and xlsx.status_code == 200
        and xlsx_total == Decimal("60")
        and erp.status_code == 201
        and erp.json()["status"] == "SUCCEEDED"
        and metrics_match
    )

    out_dir = EVIDENCE_DIR / "Q17"
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "case": "Q17",
        "priority": "P0",
        "passed": passed,
        "environment": {
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "git": git_state,
            "database_dialect": db_dialect,
            "ai_mode": "off",
            "erp_mode": "mock",
            "api_keys_configured": False,
        },
        "actual": {
            "fresh_clone_contains_env_files": has_env_in_clone,
            "ingest_status": ingest_res.status,
            "products_count": ingest_res.products_count,
            "aliases_count": ingest_res.aliases_count,
            "v17_nord": {
                "route": d_n["route"],
                "sku": d_n["sku"],
                "total_cents": d_n["total_cents"],
            },
            "v17_sud": {
                "route": d_s["route"],
                "sku": d_s["sku"],
                "total_cents": d_s["total_cents"],
            },
            "rebuilt_xlsx_status": xlsx.status_code,
            "rebuilt_xlsx_total_eur": str(xlsx_total),
            "mock_erp_export_status": erp.status_code,
            "rescored_test_metrics_exact_match": metrics_match,
        },
    }
    (out_dir / "result.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    lines = [
        "# Acceptance Evidence Q17 · Offline clean-clone and clean-DB reproducibility",
        "",
        f"- **Result:** {'PASSED' if passed else 'FAILED'}",
        f"- **Timestamp (UTC):** `{payload['environment']['timestamp_utc']}`",
        f"- **Git commit:** `{git_state['commit']}` (dirty: `{git_state['dirty']}`)",
        f"- **Clean DB dialect:** `{db_dialect}` · `AI_MODE=off` · `ERP_MODE=mock` · "
        "API keys: `none`",
        "",
        "## Summary",
        f"- Cloned repository into a fresh temp directory; `.env` / `.env.odoo` present: "
        f"`{has_env_in_clone}`.",
        f"- Ran `alembic upgrade head` and ingested catalog from scratch: "
        f"`{ingest_res.products_count}` SKUs, `{ingest_res.aliases_count}` aliases.",
        f"- Reproduced V-17 offline: Nord = `{d_n['route']}` (`{d_n['sku']}`, `36.00 EUR`), "
        f"Sud = `{d_s['route']}` (`{d_s['sku']}`, `45.00 EUR`).",
        f"- Rebuilt 2-line Nord quote XLSX (`{xlsx_total} EUR`) and mock ERP draft "
        f"(HTTP `{erp.status_code}`) with zero API keys.",
        f"- Re-scored saved `locked-config-b-test.jsonl` offline: exact match with recorded "
        f"report metrics = `{metrics_match}`.",
        "",
        "Full JSON details are stored in `result.json`.",
    ]
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"Q17": passed, "metrics_match": metrics_match}, indent=2))
    return 0 if passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Week 6 Q16/Q17 evidence.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p16 = sub.add_parser("q16", help="Record Q16 from scored blind test report.")
    p16.add_argument("--report", type=Path, required=True)

    p17 = sub.add_parser("q17", help="Run Q17 offline fresh-clone & clean-DB check.")
    p17.add_argument("--predictions", type=Path, required=True)
    p17.add_argument("--reference-report", type=Path, required=True)
    p17.add_argument("--pg-admin-url", type=str, default=None)

    args = parser.parse_args()
    if args.cmd == "q16":
        return _run_q16(args.report)
    return _run_q17(args.predictions, args.reference_report, args.pg_admin_url)


if __name__ == "__main__":
    raise SystemExit(main())
