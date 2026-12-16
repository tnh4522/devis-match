"""Run clean-database Week 1 acceptance checks (Q01 & Q02) and write evidence files.

Usage:
    python scripts/verify_week1.py
    python scripts/verify_week1.py --database-url postgresql+psycopg://...

When `--database-url` is omitted, a fresh temporary SQLite database (with
`PRAGMA foreign_keys=ON`) is used and the resulting evidence explicitly records
`sqlite` vs `postgresql` so PostgreSQL verification is never overstated.
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
CATALOG_DIR = REPO_ROOT / "data" / "catalog"
EVIDENCE_DIR = REPO_ROOT / "evidence"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import Engine, func, select, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.catalog.ingest import (  # noqa: E402
    AliasRow,
    CatalogBundle,
    CatalogIngestError,
    CustomerRow,
    ProductRow,
    ingest_catalog,
    ingest_catalog_bundle,
)
from app.catalog.models import (  # noqa: E402
    CatalogVersion,
    Customer,
    CustomerAlias,
    Product,
)
from app.core.config import Settings  # noqa: E402
from app.db.session import build_engine, build_session_factory, get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.matching.demo_v17 import EXTENDED_CASES  # noqa: E402
from app.matching.structured import StructuredLineInput, evaluate_structured_line  # noqa: E402


def _git_info() -> dict[str, Any]:
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
        ).strip()
        status = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=REPO_ROOT, text=True
        ).strip()
        return {"commit": commit, "dirty": bool(status)}
    except Exception:
        return {"commit": "unknown", "dirty": True}


def _counts(engine: Engine) -> dict[str, int]:
    with build_session_factory(engine)() as session:
        return {
            "catalog_versions": session.scalar(select(func.count(CatalogVersion.id))) or 0,
            "customers": session.scalar(select(func.count(Customer.id))) or 0,
            "products": session.scalar(select(func.count(Product.id))) or 0,
            "customer_aliases": session.scalar(select(func.count(CustomerAlias.id))) or 0,
        }


def _copy_catalog(dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("customers.csv", "catalog.csv", "aliases.csv"):
        shutil.copy2(CATALOG_DIR / name, dest / name)
    return dest


def _redact_db_url(raw_url: str) -> str:
    url = make_url(raw_url)
    if url.get_backend_name() == "sqlite":
        return "sqlite:///<temp_file>"
    return url.render_as_string(hide_password=True)


def _run_alembic(db_url: str) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


def verify(db_url: str) -> dict[str, Any]:
    engine = build_engine(db_url)
    dialect = engine.dialect.name
    is_postgres = dialect == "postgresql"
    env_meta = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "python_version": platform.python_version(),
        "database_dialect": dialect,
        "database_target": _redact_db_url(db_url),
        "postgresql_verified": is_postgres,
        "erp_mode": "mock",
        "ai_mode": "off",
        "git": _git_info(),
    }

    with engine.connect() as conn:
        db_version_query = "SELECT version()" if is_postgres else "SELECT sqlite_version()"
        env_meta["database_engine_version"] = str(conn.execute(text(db_version_query)).scalar())

    engine.dispose()
    _run_alembic(db_url)

    engine = build_engine(db_url)
    factory = build_session_factory(engine)
    try:
        # Health check against migrated DB
        app = create_app(
            settings=Settings(
                app_env="verify", database_url=db_url, erp_mode="mock", ai_mode="off"
            )
        )

        def _override_db():
            s = factory()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = _override_db
        with TestClient(app) as client:
            health_resp = client.get("/health")
        health_check = {"status_code": health_resp.status_code, "body": health_resp.json()}

        # Q01: Data integrity, idempotency, and rollback on faulty batches
        run1 = ingest_catalog(factory, CATALOG_DIR, notes="verify_week1_initial")
        counts_after_run1 = _counts(engine)

        run2 = ingest_catalog(factory, CATALOG_DIR, notes="verify_week1_rerun")
        counts_after_run2 = _counts(engine)

        fault_results: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            dup_dir = _copy_catalog(tmp_path / "dup_sku")
            with (dup_dir / "catalog.csv").open("a", encoding="utf-8", newline="") as f:
                f.write("CHC-06-020-A2,Dup,CHC,6,20,A2,100,12.00\n")
            try:
                ingest_catalog(factory, dup_dir)
                fault_results.append({"case": "duplicate_sku", "rejected": False})
            except CatalogIngestError as exc:
                fault_results.append(
                    {
                        "case": "duplicate_sku",
                        "rejected": True,
                        "error": str(exc),
                        "counts_after": _counts(engine),
                    }
                )

            bad_alias_dir = _copy_catalog(tmp_path / "bad_alias")
            with (bad_alias_dir / "aliases.csv").open("a", encoding="utf-8", newline="") as f:
                f.write("cust_atelier_nord,Atelier Nord,Z-99,NONEXISTENT-SKU\n")
            try:
                ingest_catalog(factory, bad_alias_dir)
                fault_results.append({"case": "alias_missing_sku", "rejected": False})
            except CatalogIngestError as exc:
                fault_results.append(
                    {
                        "case": "alias_missing_sku",
                        "rejected": True,
                        "error": str(exc),
                        "counts_after": _counts(engine),
                    }
                )

        # DB-level transaction rollback check (bypasses CSV pre-validation)
        bad_bundle = CatalogBundle(
            customers=(
                CustomerRow("cust_atelier_nord", "Atelier Nord"),
                CustomerRow("cust_ghost", "Ghost Rollback"),
            ),
            products=(ProductRow("CHC-04-012-A2", "Vis", "CHC", 4, 12, "A2", 100, 800),),
            aliases=(AliasRow("cust_ghost", "Ghost Rollback", "G-1", "G1", "NO-SUCH-SKU"),),
        )
        try:
            ingest_catalog_bundle(factory, bad_bundle, "f" * 64)
            fault_results.append({"case": "db_fk_rollback", "rejected": False})
        except CatalogIngestError as exc:
            fault_results.append(
                {
                    "case": "db_fk_rollback",
                    "rejected": True,
                    "error": str(exc),
                    "counts_after": _counts(engine),
                }
            )

        expected_counts = {
            "catalog_versions": 1,
            "customers": 2,
            "products": 120,
            "customer_aliases": 12,
        }
        q01_passed = (
            health_check["status_code"] == 200
            and run1.status == "SUCCEEDED"
            and run2.status == "SKIPPED_NOOP"
            and counts_after_run1 == expected_counts
            and counts_after_run2 == expected_counts
            and all(
                r.get("rejected") is True and r.get("counts_after") == expected_counts
                for r in fault_results
            )
        )

        # Q02: Customer-scoped alias matching and whole-box calculation
        with factory() as session:
            decisions = {
                label: evaluate_structured_line(session, payload).model_dump()
                for label, payload in EXTENDED_CASES
            }
            # Explicit customer-switch check (same reference, alternating customer)
            switch_check = [
                evaluate_structured_line(
                    session,
                    StructuredLineInput(customer_id=cid, requested=250, client_ref=ref),
                ).model_dump()
                for cid, ref in (
                    ("cust_atelier_nord", "V-17"),
                    ("cust_atelier_sud", "V-17"),
                    ("cust_atelier_nord", "v 17"),
                )
            ]

        dm001 = decisions["DM-001"]
        dm002 = decisions["DM-002"]
        q02_passed = (
            dm001["route"] == "PACK_REVIEW"
            and dm001["sku"] == "CHC-06-020-A2"
            and dm001["proposed"] == 300
            and dm001["total_cents"] == 3600
            and dm001["can_export"] is False
            and dm002["route"] == "DRAFT"
            and dm002["sku"] == "CHC-06-020-A4"
            and dm002["proposed"] == 250
            and dm002["total_cents"] == 4500
            and [row["sku"] for row in switch_check]
            == ["CHC-06-020-A2", "CHC-06-020-A4", "CHC-06-020-A2"]
            and decisions["DM-003"]["route"] == "CONFLICT"
            and decisions["DM-003"]["sku"] is None
            and decisions["DM-003"]["total_cents"] is None
            and decisions["DM-004"]["route"] == "DRAFT"
            and decisions["DM-005"]["route"] == "CLARIFY"
            and decisions["DM-007"]["route"] == "NO_MATCH"
            and decisions["DM-009"]["route"] == "DRAFT"
            and decisions["DM-009"]["total_cents"] == 2400
        )

        return {
            "environment": env_meta,
            "health_check": health_check,
            "Q01": {
                "passed_on_tested_db": q01_passed,
                "expected_counts": expected_counts,
                "run1": asdict(run1),
                "counts_after_run1": counts_after_run1,
                "run2": asdict(run2),
                "counts_after_run2": counts_after_run2,
                "fault_injection": fault_results,
            },
            "Q02": {
                "passed_on_tested_db": q02_passed,
                "expected": {
                    "DM-001": {
                        "route": "PACK_REVIEW",
                        "sku": "CHC-06-020-A2",
                        "proposed": 300,
                        "total_cents": 3600,
                    },
                    "DM-002": {
                        "route": "DRAFT",
                        "sku": "CHC-06-020-A4",
                        "proposed": 250,
                        "total_cents": 4500,
                    },
                },
                "actual": decisions,
                "customer_switch_sequence": [
                    {
                        "customer_id": r["customer_id"],
                        "client_ref": r["client_ref"],
                        "sku": r["sku"],
                        "route": r["route"],
                        "total_cents": r["total_cents"],
                    }
                    for r in switch_check
                ],
            },
        }
    finally:
        engine.dispose()


def write_evidence(report: dict[str, Any]) -> None:
    env = report["environment"]
    db_note = (
        f"PostgreSQL (`{env['database_engine_version']}`)"
        if env["postgresql_verified"]
        else f"SQLite (`{env['database_engine_version']}`, `PRAGMA foreign_keys=ON`) — "
        "re-run against PostgreSQL with Docker Desktop running to finalize target environment."
    )

    for code, title in (
        ("Q01", "Data integrity, idempotent re-ingest, and rollback"),
        ("Q02", "Customer-scoped alias lookup and whole-box pricing (V-17)"),
    ):
        section = report[code]
        out_dir = EVIDENCE_DIR / code
        out_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "case": code,
            "environment": env,
            "health_check": report["health_check"],
            **section,
        }
        (out_dir / "result.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

        status_label = "PASSED (on tested DB)" if section["passed_on_tested_db"] else "FAILED"
        if not env["postgresql_verified"] and section["passed_on_tested_db"]:
            status_label += " — PENDING POSTGRESQL VERIFICATION"

        lines = [
            f"# Acceptance Evidence {code} · {title}",
            "",
            f"- **Result:** {status_label}",
            f"- **Timestamp (UTC):** `{env['timestamp_utc']}`",
            f"- **Git commit:** `{env['git']['commit']}` (dirty: `{env['git']['dirty']}`)",
            f"- **Python:** `{env['python_version']}`",
            f"- **Database tested:** {db_note}",
            f"- **Integration modes:** `ERP_MODE={env['erp_mode']}`, `AI_MODE={env['ai_mode']}`",
            f"- **Health check (`/health`):** HTTP `{report['health_check']['status_code']}`",
            "",
        ]
        if code == "Q01":
            lines += [
                "## Summary",
                f"- Run 1: `{section['run1']['status']}` "
                f"(`{section['run1']['version_code']}`) -> `{section['counts_after_run1']}`",
                f"- Run 2 (identical data): `{section['run2']['status']}` "
                f"-> `{section['counts_after_run2']}`",
                "- Fault injection (all rejected, row counts preserved):",
            ]
            for fault in section["fault_injection"]:
                lines.append(
                    f"  - `{fault['case']}`: rejected=`{fault['rejected']}`, "
                    f"counts_after=`{fault.get('counts_after')}`"
                )
        else:
            dm1 = section["actual"]["DM-001"]
            dm2 = section["actual"]["DM-002"]
            dm3 = section["actual"]["DM-003"]
            lines += [
                "## Summary",
                f"- **DM-001 (Atelier Nord, 250 x V-17):** `{dm1['route']}` · "
                f"`{dm1['sku']}` · {dm1['boxes']} boxes ({dm1['proposed']} pcs, +{dm1['extra']}) "
                f"· `{dm1['total_cents']}` cents (`36.00 EUR HT`) · "
                f"`can_export={dm1['can_export']}`",
                f"- **DM-002 (Atelier Sud, 250 x V-17):** `{dm2['route']}` · "
                f"`{dm2['sku']}` · {dm2['boxes']} boxes ({dm2['proposed']} pcs, +{dm2['extra']}) "
                f"· `{dm2['total_cents']}` cents (`45.00 EUR HT`) · "
                f"`can_export={dm2['can_export']}`",
                f"- **DM-003 (Atelier Nord, 250 x V-17 inox A4):** `{dm3['route']}` · "
                f"sku=`{dm3['sku']}` · total_cents=`{dm3['total_cents']}`",
                "- Alternating customer switch Nord -> Sud -> Nord: "
                + " -> ".join(r["sku"] for r in section["customer_switch_sequence"]),
            ]

        lines += ["", "Full JSON details are stored in `result.json`."]
        (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Week 1 acceptance verification (Q01 & Q02).")
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Target database URL. Defaults to a fresh temporary SQLite database.",
    )
    args = parser.parse_args()

    if args.database_url:
        report = verify(args.database_url)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "verify_week1.sqlite3"
            report = verify(f"sqlite:///{db_file.as_posix()}")

    write_evidence(report)
    summary = {
        "database_dialect": report["environment"]["database_dialect"],
        "postgresql_verified": report["environment"]["postgresql_verified"],
        "health_status": report["health_check"]["status_code"],
        "Q01_passed_on_tested_db": report["Q01"]["passed_on_tested_db"],
        "Q02_passed_on_tested_db": report["Q02"]["passed_on_tested_db"],
    }
    print(json.dumps(summary, indent=2))
    return 0 if (summary["Q01_passed_on_tested_db"] and summary["Q02_passed_on_tested_db"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
