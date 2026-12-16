from collections.abc import Generator
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.catalog.ingest import ingest_catalog
from app.db.session import build_session_factory
from app.matching.pricing import compute_box_pricing
from app.matching.structured import StructuredLineInput, evaluate_structured_line

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CATALOG_DIR = REPO_ROOT / "data" / "catalog"


@pytest.fixture()
def seeded_session(db_engine: Engine) -> Generator[Session, None, None]:
    factory = build_session_factory(db_engine)
    ingest_catalog(factory, REAL_CATALOG_DIR)
    session = factory()
    try:
        yield session
    finally:
        session.close()


@pytest.mark.parametrize(
    ("requested", "pack_qty", "price", "boxes", "proposed", "extra", "total", "route"),
    [
        (250, 100, 1200, 3, 300, 50, 3600, "PACK_REVIEW"),
        (250, 50, 900, 5, 250, 0, 4500, "DRAFT"),
        (200, 100, 1200, 2, 200, 0, 2400, "DRAFT"),
        (201, 100, 1200, 3, 300, 99, 3600, "PACK_REVIEW"),
        (1, 50, 600, 1, 50, 49, 600, "PACK_REVIEW"),
    ],
)
def test_compute_box_pricing(
    requested: int,
    pack_qty: int,
    price: int,
    boxes: int,
    proposed: int,
    extra: int,
    total: int,
    route: str,
) -> None:
    res = compute_box_pricing(requested=requested, pack_qty=pack_qty, price_cents_box=price)
    assert res.boxes == boxes
    assert res.proposed == proposed
    assert res.extra == extra
    assert res.total_cents == total
    assert res.route == route
    assert res.currency == "EUR"


@pytest.mark.parametrize("bad", [0, -1, True, False, 1.5])
def test_compute_box_pricing_rejects_invalid(bad: object) -> None:
    with pytest.raises(ValueError):
        compute_box_pricing(requested=bad, pack_qty=100, price_cents_box=1200)  # type: ignore[arg-type]


def test_dm001_nord_v17_pack_review(seeded_session: Session) -> None:
    decision = evaluate_structured_line(
        seeded_session,
        StructuredLineInput(
            customer_id="cust_atelier_nord", line_no=1, requested=250, client_ref="V-17"
        ),
    )
    assert decision.model_dump() == {
        "customer": "Atelier Nord",
        "customer_id": "cust_atelier_nord",
        "catalog_version": "v1",
        "line_no": 1,
        "route": "PACK_REVIEW",
        "reason_code": "WHOLE_BOX_CONFIRMATION_REQUIRED",
        "client_ref": "V-17",
        "sku": "CHC-06-020-A2",
        "requested": 250,
        "pack_qty": 100,
        "boxes": 3,
        "proposed": 300,
        "extra": 50,
        "price_cents_box": 1200,
        "total_cents": 3600,
        "currency": "EUR",
        "approval_required": True,
        "can_export": False,
        "conflicts": [],
        "candidate_skus": [],
    }


def test_dm002_sud_v17_draft(seeded_session: Session) -> None:
    decision = evaluate_structured_line(
        seeded_session,
        StructuredLineInput(
            customer_id="cust_atelier_sud", line_no=1, requested=250, client_ref="V-17"
        ),
    )
    assert decision.route == "DRAFT"
    assert decision.reason_code == "EXACT_BOX_MATCH"
    assert decision.sku == "CHC-06-020-A4"
    assert decision.pack_qty == 50
    assert decision.boxes == 5
    assert decision.proposed == 250
    assert decision.extra == 0
    assert decision.price_cents_box == 900
    assert decision.total_cents == 4500
    assert decision.approval_required is True
    assert decision.can_export is False


def test_switching_customer_never_reuses_previous_result(seeded_session: Session) -> None:
    sequence = [
        ("cust_atelier_nord", "V-17", "CHC-06-020-A2", "PACK_REVIEW", 3600),
        ("cust_atelier_sud", "v 17", "CHC-06-020-A4", "DRAFT", 4500),
        ("cust_atelier_nord", "V17", "CHC-06-020-A2", "PACK_REVIEW", 3600),
        ("cust_atelier_sud", "V–17", "CHC-06-020-A4", "DRAFT", 4500),
    ]
    for cid, ref, expected_sku, expected_route, expected_total in sequence:
        res = evaluate_structured_line(
            seeded_session,
            StructuredLineInput(customer_id=cid, requested=250, client_ref=ref),
        )
        assert res.sku == expected_sku
        assert res.route == expected_route
        assert res.total_cents == expected_total


def test_dm003_and_dm004_alias_grade_conflict(seeded_session: Session) -> None:
    nord = evaluate_structured_line(
        seeded_session,
        StructuredLineInput(
            customer_id="cust_atelier_nord", requested=250, client_ref="V-17", grade="A4"
        ),
    )
    assert nord.route == "CONFLICT"
    assert nord.reason_code == "ALIAS_SPEC_CONFLICT"
    assert nord.requested == 250
    assert nord.sku is None
    assert nord.pack_qty is None
    assert nord.boxes is None
    assert nord.proposed is None
    assert nord.extra is None
    assert nord.price_cents_box is None
    assert nord.total_cents is None
    assert nord.can_export is False
    assert len(nord.conflicts) == 1
    assert nord.conflicts[0].field == "grade"
    assert nord.conflicts[0].requested == "A4"
    assert nord.conflicts[0].alias_value == "A2"

    sud = evaluate_structured_line(
        seeded_session,
        StructuredLineInput(
            customer_id="cust_atelier_sud", requested=250, client_ref="V-17", grade="A4"
        ),
    )
    assert sud.route == "DRAFT"
    assert sud.sku == "CHC-06-020-A4"
    assert sud.total_cents == 4500


def test_dm005_missing_grade_clarify(seeded_session: Session) -> None:
    res = evaluate_structured_line(
        seeded_session,
        StructuredLineInput(
            customer_id="cust_atelier_nord", requested=250, head="CHC", thread_mm=6, length_mm=20
        ),
    )
    assert res.route == "CLARIFY"
    assert res.sku is None
    assert res.total_cents is None
    assert res.requested == 250
    assert res.candidate_skus == ["CHC-06-020-A2", "CHC-06-020-A4"]


def test_dm007_unknown_length_no_match(seeded_session: Session) -> None:
    res = evaluate_structured_line(
        seeded_session,
        StructuredLineInput(
            customer_id="cust_atelier_nord",
            requested=250,
            head="CHC",
            thread_mm=6,
            length_mm=22,
            grade="A2",
        ),
    )
    assert res.route == "NO_MATCH"
    assert res.reason_code == "NO_CATALOG_MATCH"
    assert res.sku is None
    assert res.total_cents is None
    assert res.requested == 250


def test_dm009_spec_only_draft(seeded_session: Session) -> None:
    res = evaluate_structured_line(
        seeded_session,
        StructuredLineInput(
            customer_id="cust_atelier_nord",
            requested=200,
            head="CHC",
            thread_mm=6,
            length_mm=20,
            grade="A2",
        ),
    )
    assert res.route == "DRAFT"
    assert res.sku == "CHC-06-020-A2"
    assert res.boxes == 2
    assert res.proposed == 200
    assert res.total_cents == 2400


def test_unknown_client_ref_stops_before_fuzzy_or_spec_match(seeded_session: Session) -> None:
    res = evaluate_structured_line(
        seeded_session,
        StructuredLineInput(
            customer_id="cust_atelier_nord",
            requested=200,
            client_ref="Z-91",
            head="CHC",
            thread_mm=6,
            length_mm=20,
            grade="A2",
        ),
    )
    assert res.route == "NO_MATCH"
    assert res.reason_code == "UNKNOWN_CLIENT_REF"
    assert res.sku is None
    assert res.total_cents is None


def test_missing_quantity_returns_clarify_with_null_price(seeded_session: Session) -> None:
    res = evaluate_structured_line(
        seeded_session,
        StructuredLineInput(customer_id="cust_atelier_nord", client_ref="V-17", requested=None),
    )
    assert res.route == "CLARIFY"
    assert res.reason_code == "MISSING_SPEC_OR_QUANTITY"
    assert res.sku is None
    assert res.total_cents is None


@pytest.mark.parametrize("qty", [0, -10])
def test_non_positive_quantity_fails_input_validation(qty: int) -> None:
    with pytest.raises(ValidationError):
        StructuredLineInput(customer_id="cust_atelier_nord", client_ref="V-17", requested=qty)


def test_unknown_customer_raises_lookup_error(seeded_session: Session) -> None:
    with pytest.raises(LookupError):
        evaluate_structured_line(
            seeded_session,
            StructuredLineInput(customer_id="cust_nonexistent", client_ref="V-17", requested=100),
        )
