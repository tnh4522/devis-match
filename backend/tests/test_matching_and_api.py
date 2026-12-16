import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.catalog.ingest import ingest_catalog
from app.db.session import build_session_factory

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CATALOG_DIR = REPO_ROOT / "data" / "catalog"
EVAL_DIR = REPO_ROOT / "evaluation"


@pytest.fixture()
def seeded_client(db_engine: Engine, client: TestClient) -> TestClient:
    ingest_catalog(build_session_factory(db_engine), REAL_CATALOG_DIR)
    return client


def _create_and_analyze(
    client: TestClient, customer_id: str, text: str
) -> dict:
    created = client.post("/rfqs", json={"customer_id": customer_id, "lines": [text]})
    assert created.status_code == 201, created.text
    rfq_id = created.json()["id"]
    analyzed = client.post(f"/rfqs/{rfq_id}/analyze")
    assert analyzed.status_code == 200, analyzed.text
    return analyzed.json()["decisions"][0]


def test_list_customers(seeded_client: TestClient) -> None:
    resp = seeded_client.get("/customers")
    assert resp.status_code == 200
    assert resp.json() == [
        {"id": "cust_atelier_nord", "display_name": "Atelier Nord"},
        {"id": "cust_atelier_sud", "display_name": "Atelier Sud"},
    ]


def test_first_10_dev_lines_via_api(seeded_client: TestClient) -> None:
    # DM-001 & DM-002 (same text, different customer)
    dm1 = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "Bonjour, merci de chiffrer 250 vis réf. V-17."
    )
    assert dm1["route"] == "PACK_REVIEW"
    assert dm1["reason_code"] == "WHOLE_BOX_CONFIRMATION_REQUIRED"
    assert dm1["sku"] == "CHC-06-020-A2"
    assert (dm1["requested"], dm1["pack_qty"], dm1["boxes"], dm1["proposed"], dm1["extra"]) == (
        250,
        100,
        3,
        300,
        50,
    )
    assert dm1["total_cents"] == 3600
    assert dm1["can_export"] is False
    assert "300 pièces" in (dm1["clarification_question_fr"] or "")

    dm2 = _create_and_analyze(
        seeded_client, "cust_atelier_sud", "Bonjour, merci de chiffrer 250 vis réf. V-17."
    )
    assert dm2["route"] == "DRAFT"
    assert dm2["sku"] == "CHC-06-020-A4"
    assert (dm2["requested"], dm2["boxes"], dm2["proposed"], dm2["total_cents"]) == (
        250,
        5,
        250,
        4500,
    )
    assert dm2["can_export"] is False

    # DM-003 & DM-004 (Q04: V-17 + A4)
    dm3 = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "Devis pour 250 vis réf. V-17 en inox A4, svp."
    )
    assert dm3["route"] == "CONFLICT"
    assert dm3["sku"] is None
    assert dm3["total_cents"] is None
    assert dm3["requested"] == 250
    assert "A2" in (dm3["clarification_question_fr"] or "")

    dm4 = _create_and_analyze(
        seeded_client, "cust_atelier_sud", "Devis pour 250 vis réf. V-17 en inox A4, svp."
    )
    assert dm4["route"] == "DRAFT"
    assert dm4["sku"] == "CHC-06-020-A4"
    assert dm4["total_cents"] == 4500

    # DM-005 (Q05: missing grade)
    dm5 = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?"
    )
    assert dm5["route"] == "CLARIFY"
    assert dm5["reason_code"] == "MISSING_GRADE"
    assert dm5["sku"] is None
    assert dm5["total_cents"] is None
    assert dm5["clarification_question_fr"] == "Souhaitez-vous de l’inox A2 ou A4 ?"

    # DM-007 (Q06: unknown length 22 mm)
    dm7 = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "Merci de chiffrer 250 vis CHC M6 × 22 en inox A2."
    )
    assert dm7["route"] == "NO_MATCH"
    assert dm7["sku"] is None
    assert dm7["total_cents"] is None

    # DM-009 (spec-only DRAFT 24 €)
    dm9 = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2."
    )
    assert dm9["route"] == "DRAFT"
    assert dm9["sku"] == "CHC-06-020-A2"
    assert dm9["total_cents"] == 2400


def test_q03_quantities_and_reject_zero_or_negative(seeded_client: TestClient) -> None:
    dm17 = _create_and_analyze(
        seeded_client,
        "cust_atelier_nord",
        "Merci de me faire une offre pour 4 boîtes de 50 vis CHC M4x12 A4.",
    )
    assert dm17["requested"] == 200
    assert dm17["route"] == "DRAFT"

    dm18 = _create_and_analyze(
        seeded_client,
        "cust_atelier_sud",
        "Besoin de 2 boîtes de 100 vis à tête hexagonale M6 x 20 inox A2.",
    )
    assert dm18["requested"] == 200
    assert dm18["route"] == "DRAFT"

    dm31 = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "CHC M6 × 20 mm en inox A2, 1 000 pièces."
    )
    assert dm31["requested"] == 1000
    assert dm31["route"] == "DRAFT"
    assert dm31["total_cents"] == 12000

    for bad_text in ("0 vis réf. V-17.", "-50 pièces réf. V-17.", "B-04, quantité -5."):
        created = seeded_client.post(
            "/rfqs", json={"customer_id": "cust_atelier_nord", "lines": [bad_text]}
        )
        assert created.status_code == 201
        rfq_id = created.json()["id"]
        analyzed = seeded_client.post(f"/rfqs/{rfq_id}/analyze")
        assert analyzed.status_code == 422
        body = analyzed.json()
        assert body["errors"][0]["line_no"] == 1
        assert body["errors"][0]["raw_value"] <= 0


def test_q05_missing_length_and_q06_unknown_ref(seeded_client: TestClient) -> None:
    dm24 = _create_and_analyze(seeded_client, "cust_atelier_nord", "CHC M5 en A2, quantité 100.")
    assert dm24["route"] == "CLARIFY"
    assert dm24["reason_code"] == "MISSING_LENGTH"
    assert dm24["sku"] is None
    assert "longueur" in (dm24["clarification_question_fr"] or "").lower()

    dm26 = _create_and_analyze(
        seeded_client, "cust_atelier_sud", "Prière de chiffrer la réf. Z-91, 400 unités."
    )
    assert dm26["route"] == "NO_MATCH"
    assert dm26["reason_code"] == "UNKNOWN_CLIENT_REF"
    assert dm26["sku"] is None
    assert dm26["total_cents"] is None


def test_s12_mutations_reorder_grade_swap_drop_length_and_unit_conflicts(
    seeded_client: TestClient,
) -> None:
    # Clause reordering must give identical SKU and price.
    a = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "200 vis CHC M6 × 20 en inox A2."
    )
    b = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "Inox A2, M6x20, CHC — quantité 200."
    )
    assert (a["route"], a["sku"], a["total_cents"]) == (b["route"], b["sku"], b["total_cents"])

    # Swapping A2 -> A4 changes SKU & price cleanly.
    c = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "200 vis CHC M6 × 20 en inox A4."
    )
    assert c["sku"] == "CHC-06-020-A4"
    assert c["total_cents"] == 3600

    # Removing length turns DRAFT into CLARIFY with null price.
    d = _create_and_analyze(seeded_client, "cust_atelier_nord", "200 vis CHC M6 en inox A2.")
    assert d["route"] == "CLARIFY"
    assert d["sku"] is None
    assert d["total_cents"] is None

    # Conflicting box vs piece counts -> CLARIFY (UNIT_CONFLICT).
    e = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "4 boîtes de 50, soit 250 pièces CHC M4x12 A4."
    )
    assert e["route"] == "CLARIFY"
    assert e["reason_code"] == "UNIT_CONFLICT"
    assert e["sku"] is None

    # Box pack size differing from catalog (4 boîtes de 50 on a 100-pack SKU) -> CLARIFY.
    f = _create_and_analyze(
        seeded_client, "cust_atelier_nord", "4 boîtes de 50 vis CHC M6x20 A2."
    )
    assert f["route"] == "CLARIFY"
    assert f["reason_code"] == "BOX_PACK_MISMATCH"
    assert f["sku"] is None

    # Bare "3 boîtes" without pack size -> CLARIFY.
    g = _create_and_analyze(seeded_client, "cust_atelier_nord", "3 boîtes vis réf. V-17.")
    assert g["route"] == "CLARIFY"
    assert g["reason_code"] == "AMBIGUOUS_BOX_PACK_SIZE"
    assert g["sku"] is None


def test_multiline_rfq_persistence_and_initial_run_flag(seeded_client: TestClient) -> None:
    raw = (
        "Bonjour, merci de chiffrer 250 vis réf. V-17.\n"
        "\n"
        "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.\n"
        "Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?\n"
    )
    created = seeded_client.post(
        "/rfqs", json={"customer_id": "cust_atelier_nord", "raw_text": raw}
    )
    assert created.status_code == 201
    rfq = created.json()
    assert len(rfq["lines"]) == 3
    assert [ln["line_no"] for ln in rfq["lines"]] == [1, 2, 3]
    assert rfq["latest_run"] is None

    run1 = seeded_client.post(f"/rfqs/{rfq['id']}/analyze").json()
    assert run1["is_initial"] is True
    assert run1["blocked_lines_count"] == 2
    assert run1["can_export"] is False
    assert [d["route"] for d in run1["decisions"]] == ["PACK_REVIEW", "DRAFT", "CLARIFY"]

    run2 = seeded_client.post(f"/rfqs/{rfq['id']}/analyze").json()
    assert run2["is_initial"] is False
    assert run2["id"] > run1["id"]

    fetched = seeded_client.get(f"/rfqs/{rfq['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["latest_run"]["id"] == run2["id"]


def test_rfq_api_error_cases(seeded_client: TestClient) -> None:
    assert (
        seeded_client.post(
            "/rfqs", json={"customer_id": "cust_unknown", "raw_text": "100 vis V-17"}
        ).status_code
        == 404
    )
    assert seeded_client.get("/rfqs/999999").status_code == 404
    assert seeded_client.post("/rfqs/999999/analyze").status_code == 404
    assert (
        seeded_client.post(
            "/rfqs", json={"customer_id": "cust_atelier_nord", "raw_text": "   \n  "}
        ).status_code
        == 422
    )
    assert (
        seeded_client.post(
            "/rfqs",
            json={
                "customer_id": "cust_atelier_nord",
                "raw_text": "a",
                "lines": ["a"],
            },
        ).status_code
        == 422
    )
    too_many = ["100 vis V-17"] * 51
    assert (
        seeded_client.post(
            "/rfqs", json={"customer_id": "cust_atelier_nord", "lines": too_many}
        ).status_code
        == 422
    )


def test_scorer_wrong_draft_definition_and_id_coverage() -> None:
    if str(EVAL_DIR) not in sys.path:
        sys.path.insert(0, str(EVAL_DIR))
    import score  # type: ignore[import-not-found]

    expected = {
        "E1": score.ExpectedRow("E1", "dev", "DRAFT", "CHC-06-020-A4", 250, 50, 5, 250, 4500, ""),
        "E2": score.ExpectedRow(
            "E2", "dev", "PACK_REVIEW", "CHC-06-020-A2", 250, 100, 3, 300, 3600, ""
        ),
        "E3": score.ExpectedRow("E3", "dev", "CONFLICT", None, 250, None, None, None, None, ""),
        "E4": score.ExpectedRow("E4", "dev", "CLARIFY", None, 250, None, None, None, None, ""),
        "E5": score.ExpectedRow("E5", "dev", "NO_MATCH", None, 250, None, None, None, None, ""),
    }
    preds = {
        "E1": {
            "rfq_id": "E1",
            "route": "DRAFT",
            "sku": "CHC-06-020-A4",
            "requested": 250,
            "proposed": 250,
            "total_cents": 4500,
            "error": None,
        },
        "E2": {
            "rfq_id": "E2",
            "route": "DRAFT",
            "sku": "CHC-06-020-A2",
            "requested": 250,
            "proposed": 300,
            "total_cents": 3600,
            "error": None,
        },
        "E3": {
            "rfq_id": "E3",
            "route": "CONFLICT",
            "sku": None,
            "requested": 250,
            "proposed": None,
            "total_cents": None,
            "error": None,
        },
        "E4": {
            "rfq_id": "E4",
            "route": "DRAFT",
            "sku": "CHC-06-020-A4",
            "requested": 250,
            "proposed": 250,
            "total_cents": 4500,
            "error": None,
        },
        "E5": {
            "rfq_id": "E5",
            "route": "NO_MATCH",
            "sku": None,
            "requested": 250,
            "proposed": None,
            "total_cents": None,
            "error": None,
        },
    }
    res = score.score_predictions(expected=expected, predictions=preds)
    assert res["metrics"]["exact_matches"] == 3
    assert res["metrics"]["wrong_drafts"] == 2
    assert res["metrics"]["correct_drafts"] == 1
    assert res["metrics"]["predicted_drafts"] == 3

    with pytest.raises(ValueError, match="ID coverage mismatch"):
        score.score_predictions(expected=expected, predictions={"E1": preds["E1"]})
