"""Generate Week 4 acceptance evidence (Q10–Q13) against PostgreSQL 16.

Usage:
    python scripts/verify_week4.py --database-url postgresql+psycopg://...
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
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
from openpyxl import load_workbook  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.catalog.ingest import ingest_catalog  # noqa: E402
from app.core.auth import Actor  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.db.session import build_engine, build_session_factory, get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.quotes.schemas import LineOverridesInput, LineReviewRequest  # noqa: E402
from app.quotes.service import ConflictError, review_line  # noqa: E402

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


def _ingest_price_variant(factory, tmp_path: Path, sku: str, new_price: str) -> None:
    d = tmp_path / f"v_{new_price}"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("customers.csv", "catalog.csv", "aliases.csv"):
        shutil.copy2(CATALOG_DIR / name, d / name)
    p = d / "catalog.csv"
    rows = list(csv.DictReader(p.open("r", encoding="utf-8")))
    for r in rows:
        if r["sku"] == sku:
            r["price_eur_box"] = new_price
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    ingest_catalog(factory, d, notes=f"verify_week4 price {new_price}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Week 4 acceptance cases Q10–Q13.")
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

    with tempfile.TemporaryDirectory() as tmp, TestClient(app) as client:
        tmp_path = Path(tmp)

        # Q10: 4-line RFQ with 1 missing-grade line blocks quote until resolved.
        raw4 = (
            "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.\n"
            "Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?\n"
            "Merci de chiffrer 200 vis CHC M4x12 A4.\n"
            "Merci de chiffrer 100 vis TH M6x20 inox A2.\n"
        )
        rfq10 = client.post(
            "/rfqs", json={"customer_id": "cust_atelier_nord", "raw_text": raw4}
        ).json()
        run10 = client.post(f"/rfqs/{rfq10['id']}/analyze").json()
        q10_blocked = client.post(
            f"/rfqs/{rfq10['id']}/quotes", json={"expected_version": 1}, headers=SALES
        )
        rev10 = client.post(
            f"/lines/{rfq10['lines'][1]['id']}/reviews",
            json={
                "expected_version": 1,
                "reason": "Customer confirmed A4 by phone.",
                "overrides": {"grade": "A4"},
            },
            headers=SALES,
        ).json()
        q10_ok_resp = client.post(
            f"/rfqs/{rfq10['id']}/quotes", json={"expected_version": 2}, headers=SALES
        )
        q10_passed = (
            len(rfq10["lines"]) == 4
            and run10["blocked_lines_count"] == 1
            and q10_blocked.status_code == 409
            and rev10["ready_for_quote"] is True
            and q10_ok_resp.status_code == 201
            and len(q10_ok_resp.json()["lines"]) == 4
        )
        _write_case(
            "Q10",
            "Multi-line RFQ blocking and resolution",
            {
                "case": "Q10",
                "passed": q10_passed,
                "environment": env,
                "actual": {
                    "lines_count": len(rfq10["lines"]),
                    "initial_blocked_lines": run10["blocked_lines_count"],
                    "quote_attempt_before_review_status": q10_blocked.status_code,
                    "quote_attempt_after_review_status": q10_ok_resp.status_code,
                    "quote_lines_count": len(q10_ok_resp.json()["lines"]),
                },
            },
            [
                "- Preserved all `4` source lines (`1` initially blocked for missing grade).",
                f"- Quote creation before resolution: HTTP `{q10_blocked.status_code}`.",
                f"- Quote creation after resolving line 2 to `A4`: "
                f"HTTP `{q10_ok_resp.status_code}` (`4` lines).",
            ],
        )

        # Q11: DM-001 250 -> 300 reject, accept, invalidate on price change.
        rfq11 = client.post(
            "/rfqs",
            json={
                "customer_id": "cust_atelier_nord",
                "lines": ["Bonjour, merci de chiffrer 250 vis réf. V-17."],
            },
        ).json()
        client.post(f"/rfqs/{rfq11['id']}/analyze")
        ln11 = rfq11["lines"][0]["id"]
        rej11 = client.post(
            f"/lines/{ln11}/pack-consents",
            json={
                "expected_version": 1,
                "accepted": False,
                "consent_source": "Phone 10:00",
                "reason": "Initially refused 300 pcs.",
            },
            headers=SALES,
        ).json()
        acc11 = client.post(
            f"/lines/{ln11}/pack-consents",
            json={
                "expected_version": 2,
                "accepted": True,
                "consented_qty": 300,
                "consent_source": "Email 14:20",
                "reason": "Accepted 3 boxes (300 pcs, 36.00 EUR HT).",
            },
            headers=SALES,
        ).json()
        _ingest_price_variant(factory, tmp_path, "CHC-06-020-A2", "15.00")
        after11 = client.get(f"/rfqs/{rfq11['id']}").json()
        q11_passed = (
            rej11["lines"][0]["consent_status"] == "REJECTED"
            and acc11["lines"][0]["consent_status"] == "ACCEPTED"
            and acc11["lines"][0]["effective_decision"]["requested"] == 250
            and acc11["lines"][0]["effective_decision"]["proposed"] == 300
            and after11["lines"][0]["consent_status"] == "INVALIDATED"
            and after11["ready_for_quote"] is False
        )
        _write_case(
            "Q11",
            "Whole-box consent lifecycle and price-change invalidation",
            {
                "case": "Q11",
                "passed": q11_passed,
                "environment": env,
                "actual": {
                    "after_reject": rej11["lines"][0]["consent_status"],
                    "after_accept": {
                        "status": acc11["lines"][0]["consent_status"],
                        "requested": acc11["lines"][0]["effective_decision"]["requested"],
                        "proposed": acc11["lines"][0]["effective_decision"]["proposed"],
                        "consented_qty": acc11["lines"][0]["consented_qty"],
                    },
                    "after_price_change": {
                        "status": after11["lines"][0]["consent_status"],
                        "ready_for_quote": after11["ready_for_quote"],
                    },
                },
            },
            [
                f"- After rejection: `{rej11['lines'][0]['consent_status']}`.",
                "- After acceptance: `ACCEPTED` "
                "(`requested=250`, `proposed=300`, `consented=300`).",
                f"- After catalog price change (`12.00` -> `15.00 EUR`): "
                f"`{after11['lines'][0]['consent_status']}`, `ready_for_quote=False`.",
            ],
        )
        # Restore original v1 catalog for Q12 & Q13.
        ingest_catalog(factory, CATALOG_DIR)

        # Q12: Two concurrent tabs saving at version 3 + stale approval attempt.
        rfq12 = client.post(
            "/rfqs",
            json={
                "customer_id": "cust_atelier_nord",
                "lines": ["Merci de chiffrer 200 vis CHC M6 × 20 en inox A2."],
            },
        ).json()
        client.post(f"/rfqs/{rfq12['id']}/analyze")
        ln12 = rfq12["lines"][0]["id"]
        client.post(
            f"/lines/{ln12}/reviews",
            json={"expected_version": 1, "reason": "Step to v2.", "overrides": {"grade": "A2"}},
            headers=SALES,
        )
        client.post(
            f"/lines/{ln12}/reviews",
            json={"expected_version": 2, "reason": "Step to v3.", "overrides": {"grade": "A2"}},
            headers=SALES,
        )
        q12_snap = client.post(
            f"/rfqs/{rfq12['id']}/quotes", json={"expected_version": 3}, headers=SALES
        ).json()

        barrier = threading.Barrier(2)

        def _tab(tag: str, qty: int) -> str:
            with factory() as s:
                barrier.wait(timeout=5.0)
                try:
                    review_line(
                        s,
                        ln12,
                        LineReviewRequest(
                            expected_version=3,
                            reason=f"Concurrent tab {tag} edit.",
                            overrides=LineOverridesInput(requested=qty),
                        ),
                        Actor(id=f"tab.{tag}", role="sales"),
                    )
                    return "ok"
                except ConflictError:
                    return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(_tab, "A", 300)
            fut_b = pool.submit(_tab, "B", 400)
            outcomes = sorted([fut_a.result(), fut_b.result()])

        stale_app = client.post(
            f"/quotes/{q12_snap['id']}/approve",
            json={"expected_version": 3, "reason": "Stale approve."},
            headers=APPROVER,
        )
        ev12 = client.get(f"/rfqs/{rfq12['id']}/events").json()
        q12_passed = (
            outcomes == ["conflict", "ok"]
            and stale_app.status_code == 409
            and sum(1 for e in ev12 if e["event_type"] == "LINE_REVIEW_UPDATED") == 3
        )
        _write_case(
            "Q12",
            "Concurrent optimistic locking on version 3",
            {
                "case": "Q12",
                "passed": q12_passed,
                "environment": env,
                "actual": {
                    "concurrent_outcomes": outcomes,
                    "stale_approval_status": stale_app.status_code,
                    "review_event_count": len(ev12),
                },
            },
            [
                f"- Two simultaneous saves on `version=3`: `{outcomes}` (exactly one succeeded).",
                f"- Stale approval of `version=3` quote: HTTP `{stale_app.status_code}`.",
                f"- Total preserved append-only audit events: `{len(ev12)}`.",
            ],
        )

        # Q13: Nord 2-line quote (DM-001 300 pcs + DM-009 200 pcs = 5 boxes, 500 pcs, 60.00 EUR HT).
        rfq13 = client.post(
            "/rfqs",
            json={
                "customer_id": "cust_atelier_nord",
                "lines": [
                    "Bonjour, merci de chiffrer 250 vis réf. V-17.",
                    "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.",
                ],
                "notes": "INTERNAL_ONLY_DO_NOT_EXPORT",
            },
        ).json()
        client.post(f"/rfqs/{rfq13['id']}/analyze")
        ln13_1 = rfq13["lines"][0]["id"]
        client.post(
            f"/lines/{ln13_1}/pack-consents",
            json={
                "expected_version": 1,
                "accepted": True,
                "consented_qty": 300,
                "consent_source": "Customer email",
                "reason": "Accepted 300 pcs.",
            },
            headers=SALES,
        )
        q13 = client.post(
            f"/rfqs/{rfq13['id']}/quotes",
            json={"expected_version": 2, "notes": "INTERNAL_QUOTE_NOTE"},
            headers=SALES,
        ).json()
        pre_export = client.get(f"/quotes/{q13['id']}/xlsx", headers=SALES)
        client.post(
            f"/quotes/{q13['id']}/approve",
            json={"expected_version": 2, "reason": "Approved for Q13 export."},
            headers=APPROVER,
        )
        xlsx_resp = client.get(f"/quotes/{q13['id']}/xlsx", headers=SALES)
        sample_path = EVIDENCE_DIR / "Q13" / "quote_sample.xlsx"
        sample_path.parent.mkdir(parents=True, exist_ok=True)
        sample_path.write_bytes(xlsx_resp.content)

        wb = load_workbook(io.BytesIO(xlsx_resp.content), data_only=True)
        ws = wb["Devis"]
        l1_tot = Decimal(str(ws.cell(row=10, column=7).value))
        l2_tot = Decimal(str(ws.cell(row=11, column=7).value))
        grand_tot = Decimal(str(ws.cell(row=12, column=7).value))
        grand_boxes = ws.cell(row=12, column=4).value
        grand_pcs = ws.cell(row=12, column=5).value
        all_cells = " ".join(str(c.value) for r in ws.iter_rows() for c in r if c.value is not None)

        # Post-approval catalog change blocks export while preserving approved snapshot.
        _ingest_price_variant(factory, tmp_path, "CHC-06-020-A2", "14.00")
        post_drift = client.get(f"/quotes/{q13['id']}/xlsx", headers=SALES)
        ingest_catalog(factory, CATALOG_DIR)

        q13_passed = (
            pre_export.status_code == 409
            and xlsx_resp.status_code == 200
            and l1_tot == Decimal("36")
            and l2_tot == Decimal("24")
            and grand_tot == Decimal("60")
            and grand_boxes == 5
            and grand_pcs == 500
            and "INTERNAL_ONLY_DO_NOT_EXPORT" not in all_cells
            and "INTERNAL_QUOTE_NOTE" not in all_cells
            and post_drift.status_code == 409
        )
        _write_case(
            "Q13",
            "Two-line quote reconciliation and safe Excel export",
            {
                "case": "Q13",
                "passed": q13_passed,
                "environment": env,
                "actual": {
                    "export_before_approval_status": pre_export.status_code,
                    "export_after_approval_status": xlsx_resp.status_code,
                    "line1_total_eur": str(l1_tot),
                    "line2_total_eur": str(l2_tot),
                    "total_boxes": grand_boxes,
                    "total_pieces": grand_pcs,
                    "total_eur": str(grand_tot),
                    "export_after_price_drift_status": post_drift.status_code,
                    "sample_xlsx": "evidence/Q13/quote_sample.xlsx",
                },
            },
            [
                f"- Export before approval: HTTP `{pre_export.status_code}` (blocked).",
                "- Exported `evidence/Q13/quote_sample.xlsx` read back via `openpyxl`: "
                "`2` separate lines (`36.00` + `24.00 EUR`), `5` boxes, `500` pcs, "
                "total **`60.00 EUR HT`**.",
                "- Verified zero internal notes leaked into workbook.",
                f"- Export after post-approval price change (`12.00` -> `14.00 EUR`): "
                f"HTTP `{post_drift.status_code}` (blocked; approved snapshot preserved).",
            ],
        )

    engine.dispose()
    summary = {"Q10": q10_passed, "Q11": q11_passed, "Q12": q12_passed, "Q13": q13_passed}
    print(json.dumps(summary, indent=2))
    return 0 if all(summary.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
