from __future__ import annotations

from pathlib import Path

from ml.data.email_composer import compose_emails
from ml.data.generator import generate_split
from ml.data.parse_inline_gold import parse_emails_file, parse_inline_line, parse_lines_file
from ml.data.split_and_validate import verify_no_leakage
from ml.schema import NOISE_SLICE_SET

_WEIGHTS = {
    "full_spec_clean": 0.14,
    "full_spec_synonym": 0.17,
    "full_spec_typo": 0.14,
    "full_spec_reordered": 0.11,
    "full_spec_distractor": 0.10,
    "box_pack": 0.06,
    "ambiguous_box": 0.03,
    "unit_conflict": 0.03,
    "missing_grade_inox": 0.06,
    "missing_dim_or_qty": 0.04,
    "alias_ref": 0.06,
    "alias_ref_with_spec": 0.03,
    "negation": 0.05,
    "conflicting_attr": 0.03,
}


def test_generator_is_deterministic_valid_and_leak_free() -> None:
    tr1 = generate_split("train_synth", 80, seed=123, scenario_weights=_WEIGHTS)
    tr2 = generate_split("train_synth", 80, seed=123, scenario_weights=_WEIGHTS)
    assert [e.text for e in tr1] == [e.text for e in tr2]
    assert [e.slots for e in tr1] == [e.slots for e in tr2]

    blocked = {" ".join(e.text.lower().split()) for e in tr1}
    dv = generate_split(
        "dev_synth", 40, seed=456, scenario_weights=_WEIGHTS, forbidden_texts=blocked
    )
    blocked.update(" ".join(e.text.lower().split()) for e in dv)
    te = generate_split(
        "test_synth_ood", 40, seed=789, scenario_weights=_WEIGHTS, forbidden_texts=blocked
    )

    verify_no_leakage({"train_synth": tr1, "dev_synth": dv, "test_synth_ood": te})
    for ex in tr1 + dv + te:
        ex.validate()
        assert set(ex.slices) <= NOISE_SLICE_SET
        if ex.has_stainless_ambig and not ex.has_conflict:
            assert ex.slots["grade"] is None


def test_email_composer_preserves_intents() -> None:
    pool = generate_split("dev_synth", 25, seed=7, scenario_weights=_WEIGHTS)
    emails = compose_emails("dev_synth", 10, seed=9, item_pool=pool)
    assert len(emails) == 10
    for em in emails:
        intents = {ln.intent for ln in em.lines}
        assert "ITEM_LINE" in intents
        assert any(ln.rfq_example_id is not None for ln in em.lines if ln.intent == "ITEM_LINE")


def test_inline_gold_parser_lines_and_emails() -> None:
    markup = (
        "# id: G-1\n"
        "# slices: synonyms_norms, negation_and_conflict\n"
        "# customer: cust_atelier_sud\n"
        "[100|QTY:100] [vis|UNIT:PIECE] [BTR|HEAD:CHC] [M6|THREAD:6]x[20|LENGTH:20] "
        "en [316L|GRADE:A4] ([pas de A2|NEGATED_ATTR]).\n\n"
        "# id: G-2\n"
        "# slices: ambiguous_missing\n"
        "[250|QTY:250][pcs|UNIT:PIECE] [CHC|HEAD:CHC] [M6|THREAD:6]x[20|LENGTH:20] "
        "en [inox|MATERIAL_AMBIG]\n"
    )
    rows = parse_lines_file(markup, "gold_test_manual")
    assert len(rows) == 2
    assert rows[0].slots["head"] == "CHC"
    assert rows[0].slots["grade"] == "A4"
    assert rows[0].slots["requested"] == 100
    assert rows[0].has_negation is True
    assert rows[1].slots["grade"] is None
    assert rows[1].has_stainless_ambig is True
    assert rows[1].text.startswith("250pcs CHC")

    plain, spans = parse_inline_line("[4|BOX_QTY:4] [boîtes|UNIT:BOX] de [50|UNITS_PER_BOX:50]")
    assert plain == "4 boîtes de 50"
    assert len(spans) == 3

    email_txt = (
        "=== EMAIL GE-1 ===\n"
        "META|Objet : Devis\n"
        "NOISE|Bonjour,\n"
        "ITEM|- 100 vis BTR M6x20 A4\n"
        "NOISE|Merci\n"
    )
    emails = parse_emails_file(email_txt, "gold_test_manual")
    assert len(emails) == 1
    assert [ln.intent for ln in emails[0].lines] == [
        "CONTEXT_META",
        "NON_ITEM_NOISE",
        "ITEM_LINE",
        "NON_ITEM_NOISE",
    ]


def test_legacy_v1_builder_on_dev_and_challenge(tmp_path: Path) -> None:
    from ml.data.build_legacy_spans import build_legacy

    summary = build_legacy(tmp_path, include_test=False)
    assert summary["dev"]["count"] == 40
    assert summary["challenge"]["count"] == 12
