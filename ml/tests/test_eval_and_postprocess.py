from __future__ import annotations

import pytest

from ml.postprocess import assemble_slots_from_spans, normalize_client_ref_span, parse_french_int
from ml.schema import EntitySpan


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("250", 250),
        ("M6", 6),
        ("Ø8", 8),
        ("diam. M12", 12),
        ("20mm", 20),
        ("longueur 25 mm", 25),
        ("1 000", 1000),
        ("1\u00a0000", 1000),
        ("1.000", 1000),
        ("0", 0),
        ("-5", -5),
        ("cinquante", 50),
        ("cent", 100),
        ("deux cents", 200),
        ("deux cent cinquante", 250),
        ("mille cinq cents", 1500),
        ("quatre-vingts", 80),
        ("aucun nombre", None),
    ],
)
def test_parse_french_int(raw: str, expected: int | None) -> None:
    assert parse_french_int(raw) == expected


def test_normalize_client_ref_span() -> None:
    assert normalize_client_ref_span("V-17") == "V17"
    assert normalize_client_ref_span("ART. 902b") == "ART902B"
    assert normalize_client_ref_span("é-04") == "E04"


def test_assemble_slots_handles_conflict_negation_and_abstention() -> None:
    # Conflicting HEAD spans -> head slot stays None, has_conflict=True.
    res_c = assemble_slots_from_spans(
        [
            EntitySpan("HEAD", 0, 3, "CHC", "CHC", 0.99),
            EntitySpan("HEAD", 7, 10, "FHC", "FHC", 0.98),
        ]
    )
    assert res_c.has_conflict is True
    assert res_c.slots["head"] is None

    # Unit conflict: 4 boxes of 50 != 250 pcs -> requested=None, has_unit_conflict=True.
    res_u = assemble_slots_from_spans(
        [
            EntitySpan("BOX_QTY", 0, 1, "4", None, 0.99),
            EntitySpan("UNIT", 2, 8, "boîtes", "BOX", 0.99),
            EntitySpan("UNITS_PER_BOX", 12, 14, "50", None, 0.99),
            EntitySpan("QTY", 21, 24, "250", None, 0.99),
            EntitySpan("UNIT", 25, 31, "pièces", "PIECE", 0.99),
        ]
    )
    assert res_u.has_unit_conflict is True
    assert res_u.slots["requested"] is None
    assert res_u.slots["unit"] == "BOX"

    # Abstention below threshold -> moved to abstained list, not filled into slots.
    res_a = assemble_slots_from_spans(
        [
            EntitySpan("HEAD", 0, 3, "BTR", "CHC", 0.72),
            EntitySpan("GRADE", 4, 6, "A4", "A4", 0.96),
            EntitySpan("NEGATED_ATTR", 7, 16, "pas de A2", None, 0.95),
            EntitySpan("MATERIAL_AMBIG", 17, 21, "inox", None, 0.99),
        ],
        thresholds={"head": 0.90, "grade": 0.85},
    )
    assert res_a.slots["head"] is None
    assert res_a.slots["grade"] == "A4"
    assert res_a.has_negation is True
    assert res_a.has_stainless_ambig is True
    assert len(res_a.abstained) == 1
    assert res_a.abstained[0]["field"] == "head"
    assert res_a.abstained[0]["rejection_reason"] == "low_calibrated_confidence"

    # Negative/zero quantity -> recorded in invalid_quantities, never set as requested.
    res_neg = assemble_slots_from_spans([EntitySpan("QTY", 0, 2, "-5", None, 0.99)])
    assert res_neg.slots["requested"] is None
    assert len(res_neg.invalid_quantities) == 1
