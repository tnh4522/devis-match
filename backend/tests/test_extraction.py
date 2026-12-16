import csv
from pathlib import Path

import pytest

from app.extraction.normalize import normalize_french_text
from app.extraction.rules import extract_line_attributes

REPO_ROOT = Path(__file__).resolve().parents[2]
RFQ_DEV_PATH = REPO_ROOT / "data" / "rfq" / "rfq_dev.csv"


def _assert_all_spans_verbatim(text: str) -> None:
    res = extract_line_attributes(text)
    for item in res.evidence_list():
        s, e = item["start"], item["end"]
        assert 0 <= s < e <= len(text), f"Bad span {(s, e)} for {text!r}"
        assert text[s:e] == item["source_text"], (
            f"Span mismatch on {item['field']}: {text[s:e]!r} != {item['source_text']!r}"
        )
    for inv in res.invalid_quantities:
        assert text[inv.start : inv.end] == inv.source_text


def test_normalize_maps_combining_accents_and_nbsp_verbatim() -> None:
    raw = "Re\u0301f. V-17, 1\u00a0000  pie\u0300ces M6 × 20"
    nt = normalize_french_text(raw)
    assert nt.normalized == "ref. v-17, 1 000 pieces m6 x 20"
    idx_ref = nt.normalized.index("ref.")
    assert nt.original_slice(idx_ref, idx_ref + 4)[0] == "Re\u0301f."
    idx_qty = nt.normalized.index("1 000")
    assert nt.original_slice(idx_qty, idx_qty + 5)[0] == "1\u00a0000"


def test_all_40_dev_lines_have_verbatim_evidence_spans() -> None:
    with RFQ_DEV_PATH.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 40
    for row in rows:
        _assert_all_spans_verbatim(row["request_fr"])


@pytest.mark.parametrize(
    ("text", "expected_qty"),
    [
        ("CHC M6 × 20 mm en inox A2, 1 000 pièces.", 1000),
        ("CHC M6 × 20 mm en inox A2, 1\u00a0000 pièces.", 1000),
        ("CHC M6 × 20 mm en inox A2, 1\u202f000 pièces.", 1000),
        ("CHC M6x20 A2, 1000 pièces.", 1000),
        ("Merci de me faire une offre pour 4 boîtes de 50 vis CHC M4x12 A4.", 200),
        ("Besoin de 2 boîtes de 100 vis à tête hexagonale M6 x 20 inox A2.", 200),
        ("TH M8×16 inox A2 — 300 pces.", 300),
        ("B-04, M8 x 30 en inox A4, quantité 100.", 100),
        ("100 pièces, code B-04, longueur 25 mm.", 100),
    ],
)
def test_quantity_extraction_and_no_confusion_with_dimensions(
    text: str, expected_qty: int
) -> None:
    res = extract_line_attributes(text)
    assert res.invalid_quantities == []
    assert res.unit_conflict is False
    assert res.requested is not None
    assert res.requested.value == expected_qty


def test_dimension_formats_and_m5_dash_25_not_treated_as_client_ref() -> None:
    res = extract_line_attributes("Vis inox A4 tête fraisée à six pans creux M5-25, 80 pcs.")
    assert res.client_ref is None
    assert res.head is not None and res.head.value == "FHC"
    assert res.thread_mm is not None and res.thread_mm.value == 5
    assert res.length_mm is not None and res.length_mm.value == 25
    assert res.grade is not None and res.grade.value == "A4"
    assert res.requested is not None and res.requested.value == 80


def test_six_pans_digit_variant_not_mistaken_for_quantity() -> None:
    res = extract_line_attributes("Vis tête cylindrique à 6 pans creux M6x20 A2, 200 pcs.")
    assert res.head is not None and res.head.value == "CHC"
    assert res.requested is not None and res.requested.value == 200
    assert res.unit_conflict is False


def test_bare_inox_leaves_grade_none() -> None:
    res = extract_line_attributes("Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?")
    assert res.stainless_mentioned is True
    assert res.grade is None


def test_lowercase_line_extracted_properly() -> None:
    res = extract_line_attributes("50 vis chc m6 x 20 a4, svp.")
    assert res.head is not None and res.head.value == "CHC"
    assert res.thread_mm is not None and res.thread_mm.value == 6
    assert res.length_mm is not None and res.length_mm.value == 20
    assert res.grade is not None and res.grade.value == "A4"
    assert res.requested is not None and res.requested.value == 50


def test_bare_and_cued_client_refs() -> None:
    r1 = extract_line_attributes("Bonjour, merci de chiffrer 250 vis réf. V-17.")
    assert r1.client_ref is not None and r1.client_ref.value == "V-17"

    r2 = extract_line_attributes("Tarif demandé pour 120 vis K-12.")
    assert r2.client_ref is not None and r2.client_ref.value == "K-12"

    r3 = extract_line_attributes(
        "Notre code K-12, impérativement tête cylindrique à six pans creux. 200 unités."
    )
    assert r3.client_ref is not None and r3.client_ref.value == "K-12"
    assert r3.head is not None and r3.head.value == "CHC"

    r4 = extract_line_attributes("Prière de chiffrer la réf. Z-91, 400 unités.")
    assert r4.client_ref is not None and r4.client_ref.value == "Z-91"
    assert r4.requested is not None and r4.requested.value == 400


def test_consistent_and_conflicting_box_and_piece_quantities() -> None:
    ok = extract_line_attributes("4 boîtes de 50 (soit 200 pièces) vis CHC M4x12 A4.")
    assert ok.unit_conflict is False
    assert ok.requested is not None and ok.requested.value == 200

    bad = extract_line_attributes("4 boîtes de 50, soit 250 pièces vis CHC M4x12 A4.")
    assert bad.unit_conflict is True
    assert bad.requested is None


@pytest.mark.parametrize(
    ("text", "expected_val"),
    [
        ("Merci de chiffrer 0 vis réf. V-17.", 0),
        ("Merci de chiffrer -50 vis réf. V-17.", -50),
        ("B-04, quantité 0.", 0),
        ("B-04, quantité: -10.", -10),
        ("0 boîtes de 50 vis CHC M4x12 A4.", 0),
        ("-2 boîtes de 50 vis CHC M4x12 A4.", -2),
        ("2 boîtes de 0 vis CHC M4x12 A4.", 0),
        ("−100 pièces V-17", -100),
    ],
)
def test_zero_and_negative_quantities_flagged_invalid(text: str, expected_val: int) -> None:
    res = extract_line_attributes(text)
    assert len(res.invalid_quantities) == 1
    assert res.invalid_quantities[0].raw_value == expected_val
    _assert_all_spans_verbatim(text)
