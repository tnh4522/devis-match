from __future__ import annotations

import csv
import io
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import Engine, func, select

from app.catalog.ingest import ingest_catalog
from app.catalog.models import Customer, CustomerAlias
from app.core.auth import Actor
from app.db.session import build_session_factory
from app.intake.models import MatchRun
from app.quotes.exporter import QUOTE_HEADERS_FR, build_quote_xlsx, safe_excel_text
from app.quotes.models import Quote, QuoteLine, ReviewEvent
from app.quotes.schemas import LineOverridesInput, LineReviewRequest
from app.quotes.service import ConflictError, review_line

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CATALOG_DIR = REPO_ROOT / "data" / "catalog"

SALES_HEADERS = {"X-Actor-Id": "alice.sales", "X-Actor-Role": "sales"}
APPROVER_HEADERS = {"X-Actor-Id": "bob.approver", "X-Actor-Role": "approver"}


def _seed_v2_with_price_change(
    db_engine: Engine, tmp_path: Path, sku: str, new_price_eur: str
) -> None:
    v2_dir = tmp_path / f"cat_v2_{sku}_{new_price_eur}"
    v2_dir.mkdir(parents=True, exist_ok=True)
    for name in ("customers.csv", "catalog.csv", "aliases.csv"):
        shutil.copy2(REAL_CATALOG_DIR / name, v2_dir / name)
    cat_path = v2_dir / "catalog.csv"
    rows = list(csv.DictReader(cat_path.open("r", encoding="utf-8")))
    for row in rows:
        if row["sku"] == sku:
            row["price_eur_box"] = new_price_eur
    with cat_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    res = ingest_catalog(build_session_factory(db_engine), v2_dir, notes="price change")
    assert res.status == "SUCCEEDED"


@pytest.fixture()
def seeded_client(db_engine: Engine, client: TestClient) -> TestClient:
    ingest_catalog(build_session_factory(db_engine), REAL_CATALOG_DIR)
    return client


def test_q10_multiline_four_lines_blocks_until_resolved(
    seeded_client: TestClient, db_engine: Engine
) -> None:
    raw = (
        "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.\n"
        "Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?\n"
        "Merci de chiffrer 200 vis CHC M4x12 A4.\n"
        "Merci de chiffrer 100 vis TH M6x20 inox A2.\n"
    )
    rfq = seeded_client.post(
        "/rfqs", json={"customer_id": "cust_atelier_nord", "raw_text": raw}
    ).json()
    assert len(rfq["lines"]) == 4

    run = seeded_client.post(f"/rfqs/{rfq['id']}/analyze").json()
    assert run["is_initial"] is True
    assert run["blocked_lines_count"] == 1

    # Quote creation must be blocked while line 2 is CLARIFY.
    blocked_resp = seeded_client.post(
        f"/rfqs/{rfq['id']}/quotes",
        json={"expected_version": 1},
        headers=SALES_HEADERS,
    )
    assert blocked_resp.status_code == 409
    assert blocked_resp.json()["code"] == "RFQ_HAS_BLOCKED_LINES"
    assert blocked_resp.json()["blocked_lines"][0]["line_no"] == 2

    # Resolve line 2 with sourced grade A4 override (250 pcs = 5 boxes of 50 -> DRAFT).
    line2_id = rfq["lines"][1]["id"]
    updated = seeded_client.post(
        f"/lines/{line2_id}/reviews",
        json={
            "expected_version": 1,
            "reason": "Customer confirmed stainless grade A4 by phone.",
            "overrides": {"grade": "A4"},
        },
        headers=SALES_HEADERS,
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["version"] == 2
    assert body["ready_for_quote"] is True
    assert body["lines"][1]["request_fr"] == "Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?"
    assert body["lines"][1]["effective_decision"]["route"] == "DRAFT"
    assert body["lines"][1]["effective_decision"]["sku"] == "CHC-06-020-A4"

    # Initial MatchRun must remain untouched with line 2 still CLARIFY.
    with build_session_factory(db_engine)() as session:
        runs = list(
            session.scalars(
                select(MatchRun).where(MatchRun.rfq_id == rfq["id"]).order_by(MatchRun.id.asc())
            ).all()
        )
        assert len(runs) == 2
        assert runs[0].is_initial is True
        assert runs[1].is_initial is False

    # Now quote creation & approval succeed.
    q = seeded_client.post(
        f"/rfqs/{rfq['id']}/quotes",
        json={"expected_version": 2},
        headers=SALES_HEADERS,
    )
    assert q.status_code == 201
    assert len(q.json()["lines"]) == 4


def test_q11_pack_consent_reject_accept_and_invalidate_on_price_change(
    seeded_client: TestClient, db_engine: Engine, tmp_path: Path
) -> None:
    rfq = seeded_client.post(
        "/rfqs",
        json={
            "customer_id": "cust_atelier_nord",
            "lines": ["Bonjour, merci de chiffrer 250 vis réf. V-17."],
        },
    ).json()
    seeded_client.post(f"/rfqs/{rfq['id']}/analyze")
    line_id = rfq["lines"][0]["id"]

    # Wrong consented_qty rejected with 422 (does not bump version).
    bad_qty = seeded_client.post(
        f"/lines/{line_id}/pack-consents",
        json={
            "expected_version": 1,
            "accepted": True,
            "consented_qty": 250,
            "consent_source": "email",
            "reason": "Wrong quantity should be rejected.",
        },
        headers=SALES_HEADERS,
    )
    assert bad_qty.status_code == 422

    # Customer rejects rounding -> remains blocked, version becomes 2.
    rej = seeded_client.post(
        f"/lines/{line_id}/pack-consents",
        json={
            "expected_version": 1,
            "accepted": False,
            "consent_source": "Phone call 10:00",
            "reason": "Customer refused 300 pcs initially.",
        },
        headers=SALES_HEADERS,
    )
    assert rej.status_code == 200
    assert rej.json()["version"] == 2
    assert rej.json()["lines"][0]["consent_status"] == "REJECTED"
    assert rej.json()["ready_for_quote"] is False

    # Customer accepts 300 pcs -> original 250 requested preserved, version becomes 3.
    acc = seeded_client.post(
        f"/lines/{line_id}/pack-consents",
        json={
            "expected_version": 2,
            "accepted": True,
            "consented_qty": 300,
            "consent_source": "Email 14:20",
            "reason": "Customer agreed to 3 boxes (300 pcs, 36.00 EUR HT).",
        },
        headers=SALES_HEADERS,
    )
    assert acc.status_code == 200
    line_data = acc.json()["lines"][0]
    assert line_data["consent_status"] == "ACCEPTED"
    assert line_data["consented_qty"] == 300
    assert line_data["effective_decision"]["requested"] == 250
    assert line_data["effective_decision"]["proposed"] == 300
    assert acc.json()["ready_for_quote"] is True

    # Catalog price changes from 12.00 to 15.00 EUR -> consent immediately invalidated.
    _seed_v2_with_price_change(db_engine, tmp_path, "CHC-06-020-A2", "15.00")
    after_price = seeded_client.get(f"/rfqs/{rfq['id']}").json()
    assert after_price["lines"][0]["consent_status"] == "INVALIDATED"
    assert after_price["ready_for_quote"] is False

    q_blocked = seeded_client.post(
        f"/rfqs/{rfq['id']}/quotes",
        json={"expected_version": 3},
        headers=SALES_HEADERS,
    )
    assert q_blocked.status_code == 409
    assert q_blocked.json()["code"] == "CATALOG_PRICE_CHANGED"

    # Re-analyze with refresh_catalog=true -> updates price to 4500 cents and logs invalidation.
    refreshed = seeded_client.post(
        f"/rfqs/{rfq['id']}/analyze",
        json={"refresh_catalog": True},
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["decisions"][0]["total_cents"] == 4500
    events = seeded_client.get(f"/rfqs/{rfq['id']}/events").json()
    assert any(e["event_type"] == "PACK_CONSENT_INVALIDATED" for e in events)


def test_q12_optimistic_locking_and_concurrent_writes_on_version_3(
    seeded_client: TestClient, db_engine: Engine
) -> None:
    rfq = seeded_client.post(
        "/rfqs",
        json={
            "customer_id": "cust_atelier_nord",
            "lines": ["Merci de chiffrer 200 vis CHC M6 × 20 en inox A2."],
        },
    ).json()
    seeded_client.post(f"/rfqs/{rfq['id']}/analyze")
    line_id = rfq["lines"][0]["id"]

    # Advance RFQ version 1 -> 2 -> 3.
    r2 = seeded_client.post(
        f"/lines/{line_id}/reviews",
        json={"expected_version": 1, "reason": "Bump to version 2.", "overrides": {"grade": "A2"}},
        headers=SALES_HEADERS,
    )
    assert r2.status_code == 200 and r2.json()["version"] == 2
    r3 = seeded_client.post(
        f"/lines/{line_id}/reviews",
        json={"expected_version": 2, "reason": "Bump to version 3.", "overrides": {"grade": "A2"}},
        headers=SALES_HEADERS,
    )
    assert r3.status_code == 200 and r3.json()["version"] == 3

    # Snapshot quote at version 3 (pending approval).
    q_v3 = seeded_client.post(
        f"/rfqs/{rfq['id']}/quotes",
        json={"expected_version": 3},
        headers=SALES_HEADERS,
    ).json()

    # Two tabs save concurrently against version 3 on PostgreSQL.
    if db_engine.dialect.name == "postgresql":
        factory = build_session_factory(db_engine)
        barrier = threading.Barrier(2)

        def _worker(tag: str, qty: int) -> str:
            with factory() as session:
                barrier.wait(timeout=5.0)
                try:
                    review_line(
                        session,
                        line_id,
                        LineReviewRequest(
                            expected_version=3,
                            reason=f"Tab {tag} updated quantity to {qty}.",
                            overrides=LineOverridesInput(requested=qty),
                        ),
                        Actor(id=f"tab.{tag}", role="sales"),
                    )
                    return "ok"
                except ConflictError:
                    return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker, "A", 300)
            f2 = pool.submit(_worker, "B", 400)
            outcomes = sorted([f1.result(), f2.result()])
        assert outcomes == ["conflict", "ok"]
    else:
        ok_resp = seeded_client.post(
            f"/lines/{line_id}/reviews",
            json={
                "expected_version": 3,
                "reason": "Tab A updated quantity.",
                "overrides": {"requested": 300},
            },
            headers=SALES_HEADERS,
        )
        assert ok_resp.status_code == 200
        stale_resp = seeded_client.post(
            f"/lines/{line_id}/reviews",
            json={
                "expected_version": 3,
                "reason": "Tab B stale update.",
                "overrides": {"requested": 400},
            },
            headers=SALES_HEADERS,
        )
        assert stale_resp.status_code == 409

    # Trying to approve stale quote at version 3 (current is 4) must return 409.
    stale_approve = seeded_client.post(
        f"/quotes/{q_v3['id']}/approve",
        json={"expected_version": 3, "reason": "Stale approval attempt."},
        headers=APPROVER_HEADERS,
    )
    assert stale_approve.status_code == 409

    # Audit history kept intact (2 initial bumps + 1 winner + quote created + quote superseded).
    events = seeded_client.get(f"/rfqs/{rfq['id']}/events").json()
    review_updates = [e for e in events if e["event_type"] == "LINE_REVIEW_UPDATED"]
    assert len(review_updates) == 3
    assert any(e["event_type"] == "QUOTE_SUPERSEDED" for e in events)


def test_q13_nord_two_line_quote_excel_export_and_post_approval_price_drift(
    seeded_client: TestClient, db_engine: Engine, tmp_path: Path
) -> None:
    rfq = seeded_client.post(
        "/rfqs",
        json={
            "customer_id": "cust_atelier_nord",
            "lines": [
                "Bonjour, merci de chiffrer 250 vis réf. V-17.",
                "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.",
            ],
            "notes": "INTERNAL_SECRET_MARGIN_35PCT",
        },
    ).json()
    seeded_client.post(f"/rfqs/{rfq['id']}/analyze")
    line1_id = rfq["lines"][0]["id"]

    # Before consent on DM-001, quote creation is blocked even though DM-009 is DRAFT.
    assert (
        seeded_client.post(
            f"/rfqs/{rfq['id']}/quotes",
            json={"expected_version": 1},
            headers=SALES_HEADERS,
        ).status_code
        == 409
    )

    # Consent DM-001 to 300 pcs.
    seeded_client.post(
        f"/lines/{line1_id}/pack-consents",
        json={
            "expected_version": 1,
            "accepted": True,
            "consented_qty": 300,
            "consent_source": "Email confirmation",
            "reason": "Accepted 300 pcs.",
        },
        headers=SALES_HEADERS,
    )

    q_resp = seeded_client.post(
        f"/rfqs/{rfq['id']}/quotes",
        json={"expected_version": 2, "notes": "DO_NOT_EXPORT_INTERNAL_NOTE"},
        headers=SALES_HEADERS,
    )
    assert q_resp.status_code == 201
    quote = q_resp.json()
    assert len(quote["lines"]) == 2  # Never merged even though both are CHC-06-020-A2.
    assert (quote["total_boxes"], quote["total_pieces"], quote["total_cents"]) == (5, 500, 6000)

    # Export before approval is blocked.
    assert seeded_client.get(f"/quotes/{quote['id']}/xlsx").status_code == 409

    # Role checks on approval: sales forbidden, self-approval forbidden, missing actor forbidden.
    assert (
        seeded_client.post(
            f"/quotes/{quote['id']}/approve",
            json={"expected_version": 2},
            headers=SALES_HEADERS,
        ).status_code
        == 403
    )
    assert (
        seeded_client.post(
            f"/quotes/{quote['id']}/approve",
            json={"expected_version": 2},
            headers={"X-Actor-Id": "alice.sales", "X-Actor-Role": "approver"},
        ).status_code
        == 403
    )
    assert (
        seeded_client.post(
            f"/quotes/{quote['id']}/approve",
            json={"expected_version": 2},
            headers={"X-Actor-Role": "approver"},
        ).status_code
        == 403
    )

    # Approve as Bob.
    app_resp = seeded_client.post(
        f"/quotes/{quote['id']}/approve",
        json={"expected_version": 2, "reason": "Verified totals and consent."},
        headers=APPROVER_HEADERS,
    )
    assert app_resp.status_code == 200
    assert app_resp.json()["status"] == "APPROVED"
    assert app_resp.json()["can_export"] is True

    # Download XLSX and verify exact contents.
    xlsx_resp = seeded_client.get(f"/quotes/{quote['id']}/xlsx", headers=SALES_HEADERS)
    assert xlsx_resp.status_code == 200
    assert (
        xlsx_resp.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

    wb = load_workbook(io.BytesIO(xlsx_resp.content), data_only=True)
    ws = wb["Devis"]
    headers = tuple(ws.cell(row=9, column=c).value for c in range(1, 8))
    assert headers == QUOTE_HEADERS_FR
    assert ws.cell(row=10, column=1).value == "CHC-06-020-A2"
    assert ws.cell(row=10, column=4).value == 3
    assert ws.cell(row=10, column=5).value == 300
    assert Decimal(str(ws.cell(row=10, column=7).value)) == Decimal("36")
    assert ws.cell(row=11, column=1).value == "CHC-06-020-A2"
    assert ws.cell(row=11, column=4).value == 2
    assert ws.cell(row=11, column=5).value == 200
    assert Decimal(str(ws.cell(row=11, column=7).value)) == Decimal("24")
    assert ws.cell(row=12, column=4).value == 5
    assert ws.cell(row=12, column=5).value == 500
    assert Decimal(str(ws.cell(row=12, column=7).value)) == Decimal("60")

    all_text = " ".join(
        str(cell.value) for row in ws.iter_rows() for cell in row if cell.value is not None
    )
    assert "INTERNAL_SECRET_MARGIN_35PCT" not in all_text
    assert "DO_NOT_EXPORT_INTERNAL_NOTE" not in all_text
    assert "bob.approver" not in all_text

    # Change catalog price AFTER approval -> export blocked, immutable snapshot preserved.
    _seed_v2_with_price_change(db_engine, tmp_path, "CHC-06-020-A2", "14.00")
    drift_export = seeded_client.get(f"/quotes/{quote['id']}/xlsx", headers=SALES_HEADERS)
    assert drift_export.status_code == 409
    assert drift_export.json()["code"] == "CATALOG_PRICE_CHANGED"
    saved_q = seeded_client.get(f"/quotes/{quote['id']}").json()
    assert saved_q["status"] == "APPROVED"
    assert saved_q["total_cents"] == 6000
    assert saved_q["can_export"] is False
    assert len(saved_q["catalog_drift"]) == 2

    # Also verify revoking consent on DM-001 blocks export (after restoring price v1).
    ingest_catalog(build_session_factory(db_engine), REAL_CATALOG_DIR)
    assert seeded_client.get(f"/quotes/{quote['id']}/xlsx").status_code == 200
    seeded_client.post(
        f"/lines/{line1_id}/pack-consents",
        json={
            "expected_version": 2,
            "accepted": False,
            "consent_source": "Follow-up email",
            "reason": "Customer revoked 300 pcs consent.",
        },
        headers=SALES_HEADERS,
    )
    assert seeded_client.get(f"/quotes/{quote['id']}/xlsx").status_code == 409


def test_manual_sku_override_does_not_modify_shared_aliases(
    seeded_client: TestClient, db_engine: Engine
) -> None:
    rfq = seeded_client.post(
        "/rfqs",
        json={
            "customer_id": "cust_atelier_sud",
            "lines": ["Prière de chiffrer la réf. Z-91, 400 unités."],
        },
    ).json()
    seeded_client.post(f"/rfqs/{rfq['id']}/analyze")
    line_id = rfq["lines"][0]["id"]

    # Unknown forced_sku -> 422.
    bad = seeded_client.post(
        f"/lines/{line_id}/reviews",
        json={"expected_version": 1, "reason": "Try bad SKU.", "forced_sku": "NO-SUCH-SKU"},
        headers=SALES_HEADERS,
    )
    assert bad.status_code == 422

    ok = seeded_client.post(
        f"/lines/{line_id}/reviews",
        json={
            "expected_version": 1,
            "reason": "One-off manual selection after phone confirmation.",
            "forced_sku": "CHC-06-020-A2",
        },
        headers=SALES_HEADERS,
    )
    assert ok.status_code == 200
    assert ok.json()["lines"][0]["effective_decision"]["sku"] == "CHC-06-020-A2"

    # Shared customer_aliases count must remain strictly 12.
    with build_session_factory(db_engine)() as session:
        assert session.scalar(select(func.count(CustomerAlias.id))) == 12
        events = list(
            session.scalars(select(ReviewEvent).where(ReviewEvent.rfq_id == rfq["id"])).all()
        )
        assert events[-1].event_type == "LINE_SKU_OVERRIDDEN"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("=SUM(A1:A5)", "'=SUM(A1:A5)"),
        ("+1+2", "'+1+2"),
        ("-10", "'-10"),
        ("@CMD", "'@CMD"),
        ("  =IMPORTXML()", "'  =IMPORTXML()"),
        ("\t=1", "'\t=1"),
        ("Atelier Nord", "Atelier Nord"),
    ],
)
def test_formula_injection_escaping_in_xlsx(
    raw: str, expected: str, db_engine: Engine
) -> None:
    assert safe_excel_text(raw) == expected

    # Verify exported workbook writes malicious customer name as safe string cell.
    ingest_catalog(build_session_factory(db_engine), REAL_CATALOG_DIR)
    with build_session_factory(db_engine)() as session:
        session.add(Customer(id="cust_evil", display_name="=HYPERLINK(\"http://x\",\"click\")"))
        session.commit()
    fake_quote = Quote(
        id=1,
        quote_number="DM-Q-00001-V1",
        rfq_id=1,
        version=1,
        rfq_version=1,
        customer_id="cust_evil",
        customer_display_name="=SUM(1,2)",
        catalog_version_id=1,
        catalog_version_code="v1",
        status="APPROVED",
        currency="EUR",
        total_boxes=1,
        total_pieces=100,
        total_cents=1200,
        created_by="alice",
        approved_by="bob",
        lines=[
            QuoteLine(
                line_no=1,
                rfq_line_id=1,
                source_decision_id=1,
                sku="CHC-06-020-A2",
                name_fr="+1+1",
                requested_qty=100,
                pack_qty=100,
                boxes=1,
                delivered_qty=100,
                price_cents_box=1200,
                total_cents=1200,
                currency="EUR",
            )
        ],
    )
    data = build_quote_xlsx(fake_quote)
    wb = load_workbook(io.BytesIO(data), data_only=False)
    ws = wb["Devis"]
    assert ws["B3"].data_type == "s"
    assert ws["B3"].value == "'=SUM(1,2)"
    assert ws["B10"].data_type == "s"
    assert ws["B10"].value == "'+1+1"
