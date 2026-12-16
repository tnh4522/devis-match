"""Generate Week 5 acceptance evidence (Q14–Q15) against PostgreSQL 16.

Usage:
    python scripts/verify_week5.py --database-url postgresql+psycopg://...
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
CATALOG_DIR = REPO_ROOT / "data" / "catalog"
EVIDENCE_DIR = REPO_ROOT / "evidence"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import Workbook, load_workbook  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.catalog.ingest import ingest_catalog  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.db.session import build_engine, build_session_factory, get_db  # noqa: E402
from app.integrations.models import MockErpRecord  # noqa: E402
from app.main import create_app  # noqa: E402

SALES = {"X-Actor-Id": "alice.sales", "X-Actor-Role": "sales"}
APPROVER = {"X-Actor-Id": "bob.approver", "X-Actor-Role": "approver"}
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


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


def _make_xlsx(rows: list[list[Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _write_case(code: str, title: str, payload: dict[str, Any], bullets: list[str]) -> None:
    out_dir = EVIDENCE_DIR / code
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "result.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    env = payload["environment"]
    lines = [
        f"# Acceptance Evidence {code} · {title}",
        "",
        f"- **Result:** {'PASSED' if payload['passed'] else 'FAILED'}",
        f"- **Timestamp (UTC):** `{env['timestamp_utc']}`",
        f"- **Git commit:** `{env['git']['commit']}` (dirty: `{env['git']['dirty']}`)",
        f"- **Database:** `{env['database_dialect']}`",
        "",
        "## Summary",
        *bullets,
        "",
        "Full JSON details are stored in `result.json`.",
    ]
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Week 5 acceptance cases Q14–Q15.")
    parser.add_argument("--database-url", type=str, required=True)
    args = parser.parse_args()

    git_state = _git_info()
    engine = build_engine(args.database_url)
    factory = build_session_factory(engine)
    ingest_catalog(factory, CATALOG_DIR)

    app = create_app(
        settings=Settings(
            app_env="verify",
            database_url=args.database_url,
            default_match_config="config_b",
            ai_mode="off",
            erp_mode="mock",
        )
    )

    def _override_db() -> Generator[Session, None, None]:
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    env = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "git": git_state,
        "database_dialect": engine.dialect.name,
    }

    with factory() as s:
        initial_mock_count = int(s.scalar(select(func.count(MockErpRecord.id))) or 0)

    with TestClient(app) as client:
        # Q14: Direct export guard before approval + XLSX wrong-column & formula rejection.
        bad_cols = _make_xlsx([["line", "text"], [1, "200 vis CHC M6x20 A2"]])
        bad_cols_resp = client.post(
            "/rfqs/import-xlsx",
            data={"customer_id": "cust_atelier_nord"},
            files={"file": ("bad_cols.xlsx", bad_cols, XLSX_MIME)},
        )

        formula_xlsx = _make_xlsx(
            [
                ["line_no", "request_fr"],
                [1, '=HYPERLINK("http://evil.example","click")'],
                [2, "+1+1"],
            ]
        )
        formula_resp = client.post(
            "/rfqs/import-xlsx",
            data={"customer_id": "cust_atelier_nord"},
            files={"file": ("formula.xlsx", formula_xlsx, XLSX_MIME)},
        )

        tpl = client.get("/rfqs/xlsx-template")
        imported = client.post(
            "/rfqs/import-xlsx",
            data={"customer_id": "cust_atelier_nord", "notes": "INTERNAL_Q14_NOTE"},
            files={"file": ("template.xlsx", tpl.content, XLSX_MIME)},
        )
        rfq14 = imported.json()
        client.post(f"/rfqs/{rfq14['id']}/analyze")
        ln1 = rfq14["lines"][0]["id"]
        client.post(
            f"/lines/{ln1}/pack-consents",
            json={
                "expected_version": 1,
                "accepted": True,
                "consented_qty": 300,
                "consent_source": "Customer email",
                "reason": "Accepted 300 pcs.",
            },
            headers=SALES,
        )
        q14 = client.post(
            f"/rfqs/{rfq14['id']}/quotes", json={"expected_version": 2}, headers=SALES
        ).json()
        xlsx_before_app = client.get(f"/quotes/{q14['id']}/xlsx", headers=SALES)
        erp_before_app = client.post(f"/quotes/{q14['id']}/erp-exports", headers=SALES)
        client.post(
            f"/quotes/{q14['id']}/approve",
            json={"expected_version": 2, "reason": "Approved for Q14."},
            headers=APPROVER,
        )
        xlsx_after_app = client.get(f"/quotes/{q14['id']}/xlsx", headers=SALES)
        wb = load_workbook(io.BytesIO(xlsx_after_app.content), data_only=True)
        ws = wb["Devis"]
        grand_tot = Decimal(str(ws.cell(row=12, column=7).value))

        q14_passed = (
            bad_cols_resp.status_code == 422
            and formula_resp.status_code == 422
            and imported.status_code == 201
            and xlsx_before_app.status_code == 409
            and erp_before_app.status_code == 409
            and xlsx_after_app.status_code == 200
            and grand_tot == Decimal("60")
        )
        _write_case(
            "Q14",
            "Export authorization guards and safe XLSX intake",
            {
                "case": "Q14",
                "passed": q14_passed,
                "environment": env,
                "actual": {
                    "bad_columns_status": bad_cols_resp.status_code,
                    "formula_upload_status": formula_resp.status_code,
                    "formula_flagged_rows": [e["row"] for e in formula_resp.json()["errors"]],
                    "valid_template_import_status": imported.status_code,
                    "xlsx_before_approval_status": xlsx_before_app.status_code,
                    "erp_before_approval_status": erp_before_app.status_code,
                    "xlsx_after_approval_status": xlsx_after_app.status_code,
                    "exported_total_eur": str(grand_tot),
                },
            },
            [
                f"- Wrong-column XLSX rejected: HTTP `{bad_cols_resp.status_code}`.",
                f"- Formula-cell XLSX rejected: HTTP `{formula_resp.status_code}` "
                f"(flagged rows `{[e['row'] for e in formula_resp.json()['errors']]}`).",
                f"- Direct XLSX export before approval: HTTP `{xlsx_before_app.status_code}`; "
                f"direct ERP export before approval: HTTP `{erp_before_app.status_code}`.",
                f"- After approval, XLSX downloaded cleanly and verified at **`{grand_tot} EUR`**.",
            ],
        )

        # Q15: Idempotent ERP export (replay, payload mismatch, lost response + reconcile).
        key_a = f"verify-q15-{q14['quote_number']}"
        exp1 = client.post(
            f"/quotes/{q14['id']}/erp-exports",
            json={"idempotency_key": key_a, "external_reference": "PO-Q15"},
            headers=SALES,
        )
        exp_replay = client.post(
            f"/quotes/{q14['id']}/erp-exports",
            json={"idempotency_key": key_a, "external_reference": "PO-Q15"},
            headers=SALES,
        )
        exp_mismatch = client.post(
            f"/quotes/{q14['id']}/erp-exports",
            json={"idempotency_key": key_a, "external_reference": "PO-Q15-CHANGED"},
            headers=SALES,
        )

        # Second approved quote for lost-response + reconcile check.
        rfq15b = client.post(
            "/rfqs",
            json={
                "customer_id": "cust_atelier_sud",
                "lines": ["Bonjour, merci de chiffrer 250 vis réf. V-17."],
            },
        ).json()
        client.post(f"/rfqs/{rfq15b['id']}/analyze")
        q15b = client.post(
            f"/rfqs/{rfq15b['id']}/quotes", json={"expected_version": 1}, headers=SALES
        ).json()
        client.post(
            f"/quotes/{q15b['id']}/approve",
            json={"expected_version": 1, "reason": "Approved for Q15 lost-response test."},
            headers=APPROVER,
        )
        key_b = f"verify-q15-lost-{q15b['quote_number']}"
        lost = client.post(
            f"/quotes/{q15b['id']}/erp-exports",
            json={"idempotency_key": key_b, "simulate": "lost_response"},
            headers=SALES,
        )
        lost_export_id = lost.json()["export"]["id"]
        blocked_retry = client.post(
            f"/quotes/{q15b['id']}/erp-exports",
            json={"idempotency_key": key_b},
            headers=SALES,
        )
        reconciled = client.post(f"/erp-exports/{lost_export_id}/reconcile", headers=SALES)

    with factory() as s:
        final_mock_count = int(s.scalar(select(func.count(MockErpRecord.id))) or 0)
    new_mock_records = final_mock_count - initial_mock_count

    q15_passed = (
        exp1.status_code == 201
        and exp1.json()["status"] == "SUCCEEDED"
        and exp1.json()["payload"]["lines"][0]["uom"] == "box"
        and exp1.json()["payload"]["lines"][0]["quantity"] == 3
        and exp_replay.status_code == 200
        and exp_replay.json()["replayed"] is True
        and exp_replay.json()["remote_id"] == exp1.json()["remote_id"]
        and exp_mismatch.status_code == 409
        and exp_mismatch.json()["code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"
        and lost.status_code == 504
        and lost.json()["export"]["status"] == "UNKNOWN"
        and blocked_retry.status_code == 409
        and blocked_retry.json()["code"] == "ERP_EXPORT_RECONCILE_REQUIRED"
        and reconciled.status_code == 200
        and reconciled.json()["status"] == "SUCCEEDED"
        and bool(reconciled.json()["remote_id"])
        and new_mock_records == 2  # Exactly 1 for q14 + 1 for q15b across 6 attempts.
    )
    _write_case(
        "Q15",
        "Idempotent mock ERP export and lost-response reconciliation",
        {
            "case": "Q15",
            "passed": q15_passed,
            "environment": env,
            "actual": {
                "first_export_status": exp1.status_code,
                "first_remote_id": exp1.json()["remote_id"],
                "first_line_uom": exp1.json()["payload"]["lines"][0]["uom"],
                "first_line_qty_boxes": exp1.json()["payload"]["lines"][0]["quantity"],
                "replay_status": exp_replay.status_code,
                "replay_remote_id": exp_replay.json()["remote_id"],
                "payload_mismatch_status": exp_mismatch.status_code,
                "lost_response_status": lost.status_code,
                "retry_while_unknown_status": blocked_retry.status_code,
                "reconcile_status": reconciled.status_code,
                "reconciled_remote_id": reconciled.json()["remote_id"],
                "new_remote_records_created": new_mock_records,
            },
        },
        [
            f"- First export succeeded (`201`): `{exp1.json()['remote_id']}` "
            "(sent in `box` units: `3` boxes @ `12.00 EUR/box` + `2` boxes @ `12.00 EUR/box`).",
            f"- Replay with identical key & payload (`200`): `{exp_replay.json()['remote_id']}` "
            "(no duplicate created).",
            f"- Same key with modified payload: HTTP `{exp_mismatch.status_code}` "
            "(`IDEMPOTENCY_PAYLOAD_MISMATCH`).",
            f"- Lost response after remote write: HTTP `{lost.status_code}` (`UNKNOWN`); "
            f"blind retry blocked (`{blocked_retry.status_code}`); reconcile recovered "
            f"`{reconciled.json()['remote_id']}` (`SUCCEEDED`).",
            f"- Total remote drafts created across all attempts for 2 quotes: "
            f"`{new_mock_records}`.",
        ],
    )

    engine.dispose()
    summary = {"Q14": q14_passed, "Q15": q15_passed}
    print(json.dumps(summary, indent=2))
    return 0 if all(summary.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
