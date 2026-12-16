from __future__ import annotations

import pytest

from ml.schema import (
    BIOES_LABELS,
    ENTITY_TYPES,
    ID2LABEL,
    LABEL2ID,
    EntitySpan,
    RfqExample,
    SpanAlignmentError,
    bioes_to_spans,
    build_bioes_transition_constraints,
    empty_canonical_slots,
    spans_to_bioes,
    unicode_pretokenize,
)


def test_label_inventory_counts() -> None:
    assert len(ENTITY_TYPES) == 11
    assert len(BIOES_LABELS) == 1 + 4 * 11 == 45
    assert BIOES_LABELS[0] == "O"
    assert len(LABEL2ID) == len(ID2LABEL) == 45


@pytest.mark.parametrize(
    ("text", "expected_tokens"),
    [
        ("M6x20", ["M", "6", "x", "20"]),
        ("M6×20mm", ["M", "6", "×", "20", "mm"]),
        ("250pcs", ["250", "pcs"]),
        ("V-17", ["V", "-", "17"]),
        ("316L", ["316", "L"]),
        ("A4-80", ["A", "4", "-", "80"]),
        ("Ø6", ["Ø", "6"]),
        ("ART. 902", ["ART", ".", "902"]),
        ("l'inox", ["l", "'", "inox"]),
        ("1 000", ["1", "000"]),
        ("15/04/2026", ["15", "/", "04", "/", "2026"]),
        ("tête cylindriqe", ["tête", "cylindriqe"]),
        ("te\u0302te", ["te\u0302te"]),  # NFD combining circumflex stays attached
    ],
)
def test_unicode_pretokenize_exact_offsets(text: str, expected_tokens: list[str]) -> None:
    tokens = unicode_pretokenize(text)
    assert [t.text for t in tokens] == expected_tokens
    for tok in tokens:
        assert text[tok.start : tok.end] == tok.text
        assert tok.end > tok.start


def test_bioes_round_trip_on_compound_french_rfq() -> None:
    text = "250pcs vis BTR M6×20mm en inox 316L (pas de A2), réf. V-17."
    spans = [
        EntitySpan("QTY", 0, 3, "250", 250),
        EntitySpan("UNIT", 3, 6, "pcs", "PIECE"),
        EntitySpan("HEAD", 11, 14, "BTR", "CHC"),
        EntitySpan("THREAD", 15, 17, "M6", 6),
        EntitySpan("LENGTH", 18, 22, "20mm", 20),
        EntitySpan("GRADE", 31, 35, "316L", "A4"),
        EntitySpan("NEGATED_ATTR", 37, 46, "pas de A2"),
        EntitySpan("CLIENT_REF", 54, 58, "V-17", "V17"),
    ]
    tokens = unicode_pretokenize(text)
    tags = spans_to_bioes(tokens, spans)
    assert len(tags) == len(tokens)
    decoded = bioes_to_spans(tokens, tags, text)
    assert [(s.label, s.start, s.end, s.text) for s in decoded] == [
        (s.label, s.start, s.end, s.text) for s in spans
    ]


def test_spans_to_bioes_rejects_misaligned_and_overlapping() -> None:
    text = "250pcs M6x20"
    tokens = unicode_pretokenize(text)

    with pytest.raises(SpanAlignmentError):
        spans_to_bioes(tokens, [EntitySpan("QTY", 0, 2, "25")])

    with pytest.raises(SpanAlignmentError):
        spans_to_bioes(
            tokens,
            [
                EntitySpan("THREAD", 7, 9, "M6"),
                EntitySpan("LENGTH", 8, 12, "6x20"),
            ],
        )


def test_bioes_transition_constraints() -> None:
    start, end, trans = build_bioes_transition_constraints()
    assert start[LABEL2ID["O"]] is True
    assert start[LABEL2ID["B-HEAD"]] is True
    assert start[LABEL2ID["S-HEAD"]] is True
    assert start[LABEL2ID["I-HEAD"]] is False
    assert start[LABEL2ID["E-HEAD"]] is False

    assert end[LABEL2ID["O"]] is True
    assert end[LABEL2ID["E-HEAD"]] is True
    assert end[LABEL2ID["S-HEAD"]] is True
    assert end[LABEL2ID["B-HEAD"]] is False

    assert trans[LABEL2ID["B-HEAD"]][LABEL2ID["E-HEAD"]] is True
    assert trans[LABEL2ID["B-HEAD"]][LABEL2ID["I-HEAD"]] is True
    assert trans[LABEL2ID["B-HEAD"]][LABEL2ID["E-GRADE"]] is False
    assert trans[LABEL2ID["B-HEAD"]][LABEL2ID["O"]] is False
    assert trans[LABEL2ID["E-HEAD"]][LABEL2ID["S-GRADE"]] is True


def test_rfq_example_validation_and_round_trip() -> None:
    text = "100 vis BTR M6x20 inox"
    slots = empty_canonical_slots()
    slots.update(
        {"requested": 100, "unit": "PIECE", "head": "CHC", "thread_mm": 6, "length_mm": 20}
    )
    ex = RfqExample(
        id="ex-1",
        split="dev_synth",
        text=text,
        spans=[
            EntitySpan("QTY", 0, 3, "100", 100),
            EntitySpan("HEAD", 8, 11, "BTR", "CHC"),
            EntitySpan("THREAD", 12, 14, "M6", 6),
            EntitySpan("LENGTH", 15, 17, "20", 20),
            EntitySpan("MATERIAL_AMBIG", 18, 22, "inox"),
        ],
        slots=slots,
        slices=["synonyms_norms", "ambiguous_missing"],
        template_family_id="fam_01",
        has_stainless_ambig=True,
    )
    ex.validate()
    rebuilt = RfqExample.from_dict(ex.to_dict())
    rebuilt.validate()
    assert rebuilt.slots == ex.slots
