from __future__ import annotations

import csv
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

from app.catalog.ingest import ingest_catalog
from app.db.session import build_session_factory
from app.integrations.models import ErpExport, MockErpRecord

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CATALOG_DIR = REPO_ROOT / "data" / "catalog"
SALES = {"X-Actor-Id": "alice.sales", "X-Actor-Role": "sales"}
APPROVER = {"X-Actor-Id": "bob.approver", "X-Actor-Role": "approver"}


@pytest.fixture()
def seeded_client(client: TestClient, db_engine: Engine) -> TestClient:
    ingest_catalog(build_session_factory(db_engine), REAL_CATALOG_DIR)
    return client


def _create_approved_nord_two_line_quote(client: TestClient) -> dict:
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
            "reason": "Accepted 300 pcs.",
        },
        headers=SALES,
    )
    quote = client.post(
        f"/rfqs/{rfq['id']}/quotes",
        json={"expected_version": 2},
        headers=SALES,
    ).json()
    # Unapproved quote cannot be exported to ERP or XLSX.
    assert client.post(f"/quotes/{quote['id']}/erp-exports", headers=SALES).status_code == 409
    assert client.get(f"/quotes/{quote['id']}/xlsx", headers=SALES).status_code == 409

    approved = client.post(
        f"/quotes/{quote['id']}/approve",
        json={"expected_version": 2, "reason": "Approved for ERP test."},
        headers=APPROVER,
    )
    assert approved.status_code == 200
    return approved.json()


def _mock_record_count(engine: Engine) -> int:
    with build_session_factory(engine)() as session:
        return int(session.scalar(select(func.count(MockErpRecord.id))) or 0)


def _ingest_price_change(engine: Engine, tmp_path: Path, sku: str, new_price: str) -> None:
    d = tmp_path / f"cat_{new_price}"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("customers.csv", "catalog.csv", "aliases.csv"):
        shutil.copy2(REAL_CATALOG_DIR / name, d / name)
    p = d / "catalog.csv"
    rows = list(csv.DictReader(p.open("r", encoding="utf-8")))
    for row in rows:
        if row["sku"] == sku:
            row["price_eur_box"] = new_price
    with p.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    ingest_catalog(build_session_factory(engine), d, notes=f"test price {new_price}")


def test_q15_idempotent_export_replay_and_payload_mismatch(
    seeded_client: TestClient, db_engine: Engine
) -> None:
    quote = _create_approved_nord_two_line_quote(seeded_client)
    qid = quote["id"]
    key = f"quote-{quote['quote_number']}"

    first = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": key, "external_reference": "PO-100"},
        headers=SALES,
    )
    assert first.status_code == 201
    body1 = first.json()
    assert body1["status"] == "SUCCEEDED"
    assert body1["replayed"] is False
    assert body1["remote_id"].startswith("MOCK-SO-")
    assert body1["remote_state"] == "draft"
    assert _mock_record_count(db_engine) == 1

    # Verify box-based payload (3 boxes @ 1200 cents, NEVER 300 pcs @ 1200 cents).
    lines = body1["payload"]["lines"]
    assert len(lines) == 2
    assert (lines[0]["quantity"], lines[0]["uom"], lines[0]["unit_price_cents_box"]) == (
        3,
        "box",
        1200,
    )
    assert lines[0]["line_total_cents"] == 3600
    assert (lines[1]["quantity"], lines[1]["uom"], lines[1]["unit_price_cents_box"]) == (
        2,
        "box",
        1200,
    )
    assert body1["payload"]["total_cents"] == 6000
    assert body1["remote_snapshot"]["total_cents"] == 6000

    # Replay with exact same key & payload returns same remote_id without writing a 2nd record.
    replay = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": key, "external_reference": "PO-100"},
        headers=SALES,
    )
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert replay.json()["remote_id"] == body1["remote_id"]
    assert _mock_record_count(db_engine) == 1

    # Same key with different payload -> 409 IDEMPOTENCY_PAYLOAD_MISMATCH.
    mismatch = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": key, "external_reference": "PO-999-MODIFIED"},
        headers=SALES,
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"
    assert _mock_record_count(db_engine) == 1

    # Different key on the already-exported quote -> 409 QUOTE_ALREADY_EXPORTED.
    dup_quote = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": "brand-new-key", "external_reference": "PO-100"},
        headers=SALES,
    )
    assert dup_quote.status_code == 409
    assert dup_quote.json()["code"] == "QUOTE_ALREADY_EXPORTED"
    assert _mock_record_count(db_engine) == 1


def test_q15_lost_response_after_write_and_reconcile(
    seeded_client: TestClient, db_engine: Engine
) -> None:
    quote = _create_approved_nord_two_line_quote(seeded_client)
    qid = quote["id"]
    key = "lost-resp-key-1"

    lost = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": key, "simulate": "lost_response"},
        headers=SALES,
    )
    assert lost.status_code == 504
    exp = lost.json()["export"]
    assert exp["status"] == "UNKNOWN"
    assert exp["remote_id"] is None
    # Remote actually persisted 1 draft before the response dropped.
    assert _mock_record_count(db_engine) == 1

    # Blind retry is blocked until reconciled (both same key and different key).
    retry_same = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": key},
        headers=SALES,
    )
    assert retry_same.status_code == 409
    assert retry_same.json()["code"] == "ERP_EXPORT_RECONCILE_REQUIRED"
    assert _mock_record_count(db_engine) == 1

    retry_other = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": "lost-resp-key-2"},
        headers=SALES,
    )
    assert retry_other.status_code == 409
    assert retry_other.json()["code"] == "ERP_EXPORT_RECONCILE_REQUIRED"

    # Reconcile discovers the existing remote draft and marks SUCCEEDED without duplicating.
    rec = seeded_client.post(f"/erp-exports/{exp['id']}/reconcile", headers=SALES)
    assert rec.status_code == 200
    assert rec.json()["status"] == "SUCCEEDED"
    assert rec.json()["remote_id"].startswith("MOCK-SO-")
    assert _mock_record_count(db_engine) == 1

    # Subsequent retry with original key cleanly replays that same remote_id.
    replay = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": key},
        headers=SALES,
    )
    assert replay.status_code == 200
    assert replay.json()["remote_id"] == rec.json()["remote_id"]
    assert _mock_record_count(db_engine) == 1


def test_lost_before_write_reconcile_allows_retry_with_new_key(
    seeded_client: TestClient, db_engine: Engine
) -> None:
    quote = _create_approved_nord_two_line_quote(seeded_client)
    qid = quote["id"]

    lost = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": "timeout-before-1", "simulate": "lost_before_write"},
        headers=SALES,
    )
    assert lost.status_code == 504
    exp_id = lost.json()["export"]["id"]
    assert _mock_record_count(db_engine) == 0

    rec = seeded_client.post(f"/erp-exports/{exp_id}/reconcile", headers=SALES)
    assert rec.status_code == 200
    assert rec.json()["status"] == "FAILED"
    assert rec.json()["error_code"] == "REMOTE_NOT_FOUND_ON_RECONCILE"

    # Now retry with a new idempotency key succeeds.
    ok = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": "timeout-before-2"},
        headers=SALES,
    )
    assert ok.status_code == 201
    assert ok.json()["status"] == "SUCCEEDED"
    assert _mock_record_count(db_engine) == 1


def test_deterministic_reject_unit_mismatch_and_catalog_drift(
    seeded_client: TestClient, db_engine: Engine, tmp_path: Path
) -> None:
    quote = _create_approved_nord_two_line_quote(seeded_client)
    qid = quote["id"]

    rej = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": "reject-key-1", "simulate": "reject"},
        headers=SALES,
    )
    assert rej.status_code == 502
    assert rej.json()["export"]["status"] == "FAILED"
    assert _mock_record_count(db_engine) == 0

    uom = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": "uom-key-1", "simulate": "unit_piece_only"},
        headers=SALES,
    )
    assert uom.status_code == 422
    assert uom.json()["code"] == "ERP_UOM_MISMATCH"
    assert _mock_record_count(db_engine) == 0

    # Price drift after approval blocks ERP export too.
    _ingest_price_change(db_engine, tmp_path, "CHC-06-020-A2", "19.00")
    drift = seeded_client.post(
        f"/quotes/{qid}/erp-exports",
        json={"idempotency_key": "drift-key-1"},
        headers=SALES,
    )
    assert drift.status_code == 409
    assert drift.json()["code"] == "CATALOG_PRICE_CHANGED"
    assert _mock_record_count(db_engine) == 0

    # Listing exports returns recorded FAILED attempts.
    listed = seeded_client.get(f"/quotes/{qid}/erp-exports", headers=SALES)
    assert listed.status_code == 200
    assert len(listed.json()) == 2

    with build_session_factory(db_engine)() as session:
        assert int(session.scalar(select(func.count(ErpExport.id))) or 0) == 2
