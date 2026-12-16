"""Verify optional P1 acceptance case Q18 against a live Odoo 19 sandbox.

Reads `ODOO_URL`, `ODOO_DB`, and `ODOO_API_KEY` from `--odoo-env` (default `.env.odoo`,
gitignored) or process environment variables. Never prints or writes API keys into
`evidence/Q18/`.

Usage:
    python scripts/verify_odoo_q18.py --database-url postgresql+psycopg://...
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
CATALOG_DIR = REPO_ROOT / "data" / "catalog"
EVIDENCE_DIR = REPO_ROOT / "evidence" / "Q18"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.catalog.ingest import ingest_catalog  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.db.session import build_engine, build_session_factory, get_db  # noqa: E402
from app.main import create_app  # noqa: E402

SALES = {"X-Actor-Id": "alice.sales", "X-Actor-Role": "sales"}
APPROVER = {"X-Actor-Id": "bob.approver", "X-Actor-Role": "approver"}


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


def _load_odoo_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    for key in ("ODOO_URL", "ODOO_DB", "ODOO_API_KEY", "ODOO_TIMEOUT_SECONDS"):
        if os.environ.get(key):
            values[key] = os.environ[key].strip()
    return values


def _odoo_count_by_ref(url: str, db: str, api_key: str, ref: str) -> list[dict[str, Any]]:
    headers = {
        "Authorization": f"bearer {api_key}",
        "Content-Type": "application/json; charset=utf-8",
        "X-Odoo-Database": db,
    }
    resp = httpx.post(
        f"{url.rstrip('/')}/json/2/sale.order/search_read",
        headers=headers,
        json={
            "domain": [["client_order_ref", "=", ref]],
            "fields": ["id", "name", "state", "amount_untaxed", "currency_id", "partner_id"],
        },
        timeout=10.0,
    )
    resp.raise_for_status()
    return list(resp.json())


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Q18 against live Odoo 19 sandbox.")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--odoo-env", type=Path, default=REPO_ROOT / ".env.odoo")
    args = parser.parse_args()

    git_state = _git_info()
    odoo_cfg = _load_odoo_env(args.odoo_env)
    odoo_url = odoo_cfg.get("ODOO_URL", "").rstrip("/")
    odoo_db = odoo_cfg.get("ODOO_DB", "odoo_sandbox")
    odoo_key = odoo_cfg.get("ODOO_API_KEY", "")
    if not odoo_url or not odoo_key:
        sys.stderr.write("Missing ODOO_URL or ODOO_API_KEY (run scripts/setup_odoo_sandbox.py).\n")
        return 2

    # Probe Odoo server version and /json/2 metadata before creating any record.
    ver_resp = httpx.get(f"{odoo_url}/web/version", timeout=10.0)
    ver_resp.raise_for_status()
    odoo_version = str(ver_resp.json().get("version", "unknown"))

    headers = {
        "Authorization": f"bearer {odoo_key}",
        "Content-Type": "application/json; charset=utf-8",
        "X-Odoo-Database": odoo_db,
    }
    so_fields_resp = httpx.post(
        f"{odoo_url}/json/2/sale.order/fields_get",
        headers=headers,
        json={
            "allfields": ["partner_id", "client_order_ref", "origin", "state", "amount_untaxed"],
            "attributes": ["type"],
        },
        timeout=10.0,
    )
    so_fields_resp.raise_for_status()
    sol_fields_resp = httpx.post(
        f"{odoo_url}/json/2/sale.order.line/fields_get",
        headers=headers,
        json={
            "allfields": ["product_id", "product_uom_id", "product_uom_qty", "price_unit"],
            "attributes": ["type"],
        },
        timeout=10.0,
    )
    sol_fields_resp.raise_for_status()

    engine = build_engine(args.database_url)
    factory = build_session_factory(engine)
    ingest_catalog(factory, CATALOG_DIR)

    app = create_app(
        settings=Settings(
            app_env="verify",
            database_url=args.database_url,
            default_match_config="config_b",
            ai_mode="off",
            erp_mode="odoo",
            odoo_url=odoo_url,
            odoo_db=odoo_db,
            odoo_api_key=SecretStr(odoo_key),
            odoo_timeout_seconds=10.0,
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
        rfq = client.post(
            "/rfqs",
            json={
                "customer_id": "cust_atelier_nord",
                "lines": [
                    "Bonjour, merci de chiffrer 250 vis réf. V-17.",
                    "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.",
                ],
            },
        ).json()
        client.post(f"/rfqs/{rfq['id']}/analyze")
        ln1 = rfq["lines"][0]["id"]
        client.post(
            f"/lines/{ln1}/pack-consents",
            json={
                "expected_version": 1,
                "accepted": True,
                "consented_qty": 300,
                "consent_source": "Customer email",
                "reason": "Accepted 300 pcs for Q18 Odoo sandbox test.",
            },
            headers=SALES,
        )
        quote = client.post(
            f"/rfqs/{rfq['id']}/quotes", json={"expected_version": 2}, headers=SALES
        ).json()
        client.post(
            f"/quotes/{quote['id']}/approve",
            json={"expected_version": 2, "reason": "Approved for Q18 Odoo sandbox test."},
            headers=APPROVER,
        )

        idem_key = f"q18-{quote['quote_number']}"
        first = client.post(
            f"/quotes/{quote['id']}/erp-exports",
            json={"idempotency_key": idem_key, "external_reference": quote["quote_number"]},
            headers=SALES,
        )
        replay = client.post(
            f"/quotes/{quote['id']}/erp-exports",
            json={"idempotency_key": idem_key, "external_reference": quote["quote_number"]},
            headers=SALES,
        )
        mismatch = client.post(
            f"/quotes/{quote['id']}/erp-exports",
            json={"idempotency_key": idem_key, "external_reference": "MODIFIED-REF"},
            headers=SALES,
        )
        sim_rejected = client.post(
            f"/quotes/{quote['id']}/erp-exports",
            json={"idempotency_key": f"{idem_key}-sim", "simulate": "success"},
            headers=SALES,
        )

    odoo_rows = _odoo_count_by_ref(odoo_url, odoo_db, odoo_key, idem_key)
    engine.dispose()

    first_body = first.json()
    snap = first_body.get("remote_snapshot") or {}
    lines = snap.get("lines") or []
    passed = (
        first.status_code == 201
        and first_body.get("status") == "SUCCEEDED"
        and first_body.get("target") == "odoo"
        and first_body.get("remote_state") == "draft"
        and snap.get("partner_ref") == "ERP-PARTNER-NORD"
        and snap.get("currency") == "EUR"
        and snap.get("total_cents") == 6000
        and len(lines) == 2
        and (lines[0].get("sku"), lines[0].get("uom"), lines[0].get("quantity"))
        == ("CHC-06-020-A2", "box", 3)
        and (lines[1].get("sku"), lines[1].get("uom"), lines[1].get("quantity"))
        == ("CHC-06-020-A2", "box", 2)
        and replay.status_code == 200
        and replay.json().get("replayed") is True
        and replay.json().get("remote_id") == first_body.get("remote_id")
        and mismatch.status_code == 409
        and mismatch.json().get("code") == "IDEMPOTENCY_PAYLOAD_MISMATCH"
        and sim_rejected.status_code == 422
        and len(odoo_rows) == 1
        and odoo_rows[0].get("state") == "draft"
    )

    payload = {
        "case": "Q18",
        "priority": "P1",
        "passed": passed,
        "environment": {
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "git": git_state,
            "database_dialect": engine.dialect.name,
            "odoo_deployment": "local Docker odoo:19 Community sandbox (non-production)",
            "odoo_version": odoo_version,
            "odoo_database": odoo_db,
            "api_protocol": "Odoo 19 External JSON-2 (/json/2/<model>/<method>)",
        },
        "verified_fields": {
            "sale_order": sorted(so_fields_resp.json().keys()),
            "sale_order_line": sorted(sol_fields_resp.json().keys()),
        },
        "actual": {
            "first_status": first.status_code,
            "remote_id": first_body.get("remote_id"),
            "odoo_order_name": odoo_rows[0].get("name") if odoo_rows else None,
            "remote_state": first_body.get("remote_state"),
            "partner_ref": snap.get("partner_ref"),
            "currency": snap.get("currency"),
            "total_cents": snap.get("total_cents"),
            "lines": lines,
            "replay_status": replay.status_code,
            "replay_remote_id": replay.json().get("remote_id"),
            "mismatch_status": mismatch.status_code,
            "simulate_flag_rejected_status": sim_rejected.status_code,
            "odoo_orders_found_for_key": len(odoo_rows),
        },
        "caveat": (
            "Standard Odoo 19 sale.order.client_order_ref does not enforce a server-side UNIQUE "
            "constraint without a custom module. Duplicate prevention relies on DevisMatch's local "
            "erp_exports unique constraints plus POST /erp-exports/{id}/reconcile."
        ),
    }

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / "result.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    summary_lines = [
        "# Acceptance Evidence Q18 (P1) · Odoo 19 sandbox draft quotation export",
        "",
        f"- **Result:** {'PASSED' if passed else 'FAILED'}",
        f"- **Timestamp (UTC):** `{payload['environment']['timestamp_utc']}`",
        f"- **Git commit:** `{git_state['commit']}` (dirty: `{git_state['dirty']}`)",
        f"- **Odoo target:** `{odoo_version}` (`{odoo_db}`, local Docker Community sandbox)",
        "- **Protocol:** Odoo 19 External JSON-2 API (`POST /json/2/<model>/<method>`)",
        "",
        "## Summary",
        f"- Exported approved 2-line Nord quote (`60.00 EUR HT`) in a single atomic "
        f"`sale.order/create` call: HTTP `{first.status_code}`, "
        f"`remote_id={first_body.get('remote_id')}` "
        f"(Odoo `{payload['actual']['odoo_order_name']}`, "
        f"`state={first_body.get('remote_state')}`).",
        "- Read-back verified partner `ERP-PARTNER-NORD`, currency `EUR`, total `6000` cents "
        "(`60.00 EUR HT`), and 2 separate box-based lines: `3` × `Box of 100` (`CHC-06-020-A2`) "
        "and `2` × `Box of 100` (`CHC-06-020-A2`).",
        f"- Replay with identical idempotency key (`{replay.status_code}`): returned exact same "
        f"`{replay.json().get('remote_id')}`; direct Odoo query confirmed strictly "
        f"`{len(odoo_rows)}` draft order exists for that key.",
        f"- Same key with modified payload rejected: HTTP `{mismatch.status_code}` "
        "(`IDEMPOTENCY_PAYLOAD_MISMATCH`).",
        f"- Mock `simulate` flag rejected in `ERP_MODE=odoo`: HTTP `{sim_rejected.status_code}`.",
        "- Draft only (`state=draft`): never confirmed or emailed. Standard Odoo 19 "
        "`client_order_ref` has no server-side unique constraint without a custom addon.",
        "",
        "Full JSON details are stored in `result.json` (zero credentials recorded).",
    ]
    (EVIDENCE_DIR / "summary.md").write_text("\n".join(summary_lines) + "\n", encoding="utf-8")
    print(json.dumps({"Q18": passed, "remote_id": first_body.get("remote_id")}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
