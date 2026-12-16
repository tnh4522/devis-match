"""Programmatic French RFQ line generator with exact character-level span offsets.

Zero external LLM APIs are used. Every line is built by composing `SegmentBuilder`
pieces (applying optional character noise *inside* each segment before appending),
guaranteeing exact `[start, end)` offsets and 100% BIOES alignment.
"""

from __future__ import annotations

import random
from typing import Any

from ml.data.lexicons import (
    ADVERSARIAL_SUFFIXES,
    AMBIG_MATERIAL_FORMS,
    AMBIG_MATERIAL_PREFIXES,
    BOX_COUNTS,
    BOX_PACK_SIZES,
    CATALOG_V1_LENGTHS,
    CATALOG_V1_THREADS,
    CLOSERS_BY_SPLIT,
    COMMON_QUANTITIES,
    CUSTOMERS,
    DEV_TEMPLATE_FAMILIES,
    EXTRA_TRAIN_LENGTHS,
    EXTRA_TRAIN_THREADS,
    FRENCH_SMALL_WORDS,
    GRADE_CANONICAL,
    GRADE_PREFIXES,
    GRADE_SYNONYMS_OOD,
    GRADE_SYNONYMS_TRAIN,
    HEAD_CANONICAL,
    HEAD_SYNONYMS_OOD,
    HEAD_SYNONYMS_TRAIN,
    NEGATION_TRIGGERS,
    OOD_LENGTHS,
    OOD_THREADS,
    OPENERS_BY_SPLIT,
    PRODUCT_NOUNS,
    QTY_LABELS,
    REF_LABELS,
    TEST_TEMPLATE_FAMILIES,
    TRAIN_TEMPLATE_FAMILIES,
    UNIT_BOX_FORMS,
    UNIT_BOX_SINGULAR,
    UNIT_PIECE_FORMS,
    UNIT_PIECE_SINGULAR,
    format_quantity,
    sample_distractor,
    sample_synthetic_client_ref,
)
from ml.data.noise import apply_case_only, apply_text_noise
from ml.schema import EntitySpan, RfqExample, empty_canonical_slots

BULLETS: tuple[str, ...] = ("", "", "", "", "- ", "• ", "* ", "— ")


class SegmentBuilder:
    """Concatenates plain text and entity spans while tracking exact char offsets."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._length: int = 0
        self.spans: list[EntitySpan] = []

    def add(self, text: str) -> None:
        if not text:
            return
        self._parts.append(text)
        self._length += len(text)

    def add_span(
        self,
        text: str,
        label: str,
        canonical: str | int | None = None,
    ) -> None:
        if not text or not text.strip():
            raise ValueError(f"Empty span text for label {label!r}")
        lead_len = len(text) - len(text.lstrip())
        trail_len = len(text) - len(text.rstrip())
        if lead_len:
            self.add(text[:lead_len])
        core = text[lead_len : len(text) - trail_len if trail_len else len(text)]
        start = self._length
        self.add(core)
        end = self._length
        self.spans.append(
            EntitySpan(label=label, start=start, end=end, text=core, canonical=canonical)
        )
        if trail_len:
            self.add(text[len(text) - trail_len :])

    def add_space(self) -> None:
        if not self._parts:
            return
        last = self._parts[-1]
        if last and not last[-1].isspace() and last[-1] not in "([{/":
            self.add(" ")

    def build(self) -> tuple[str, list[EntitySpan]]:
        return "".join(self._parts), list(self.spans)


def _families_for_split(split: str) -> tuple[str, ...]:
    if split == "train_synth":
        return TRAIN_TEMPLATE_FAMILIES
    if split == "dev_synth":
        return DEV_TEMPLATE_FAMILIES
    return TEST_TEMPLATE_FAMILIES


def _sample_dims(
    rng: random.Random, split: str, *, force_ood: bool = False
) -> tuple[int, int, bool]:
    if split == "test_synth_ood" and (force_ood or rng.random() < 0.25):
        if rng.random() < 0.5:
            return rng.choice(OOD_THREADS), rng.choice(CATALOG_V1_LENGTHS + OOD_LENGTHS), True
        return rng.choice(CATALOG_V1_THREADS + OOD_THREADS), rng.choice(OOD_LENGTHS), True
    if rng.random() < 0.22:
        t = rng.choice(CATALOG_V1_THREADS + EXTRA_TRAIN_THREADS)
        l_mm = rng.choice(CATALOG_V1_LENGTHS + EXTRA_TRAIN_LENGTHS)
        return t, l_mm, False
    return rng.choice(CATALOG_V1_THREADS), rng.choice(CATALOG_V1_LENGTHS), False


def _sample_head_surface(
    rng: random.Random,
    head: str,
    split: str,
    *,
    use_synonym: bool,
    noisy: bool,
) -> tuple[str, bool]:
    is_ood = False
    if use_synonym:
        if split == "test_synth_ood" and rng.random() < 0.35:
            form = rng.choice(HEAD_SYNONYMS_OOD[head])
            is_ood = True
        else:
            form = rng.choice(HEAD_SYNONYMS_TRAIN[head])
    else:
        form = rng.choice(HEAD_CANONICAL[head])
    if noisy:
        if len(form) <= 4:
            form = apply_case_only(form, rng, prob=0.45)
        else:
            form = apply_text_noise(form, rng, drop_accent_prob=0.65, typo_word_prob=0.55)
    else:
        form = apply_case_only(form, rng, prob=0.12)
    return form, is_ood


def _sample_grade_surface(
    rng: random.Random,
    grade: str,
    split: str,
    *,
    use_synonym: bool,
    noisy: bool,
) -> tuple[str, bool]:
    is_ood = False
    if use_synonym:
        if split == "test_synth_ood" and rng.random() < 0.30:
            form = rng.choice(GRADE_SYNONYMS_OOD[grade])
            is_ood = True
        else:
            form = rng.choice(GRADE_SYNONYMS_TRAIN[grade])
    else:
        form = rng.choice(GRADE_CANONICAL[grade])
    form = apply_case_only(form, rng, prob=0.5 if noisy else 0.1)
    return form, is_ood


def _emit_dim_pair(
    b: SegmentBuilder,
    rng: random.Random,
    thread_mm: int | None,
    length_mm: int | None,
    *,
    noisy: bool,
) -> None:
    if thread_mm is not None and length_mm is not None:
        style = rng.choice(("compact", "spaced", "times", "dash", "mm", "explicit", "slash"))
        m_char = "m" if (noisy and rng.random() < 0.45) else "M"
        if style == "compact":
            b.add_span(f"{m_char}{thread_mm}", "THREAD", thread_mm)
            b.add(rng.choice(("x", "X", "×")))
            b.add_span(f"{length_mm}", "LENGTH", length_mm)
        elif style == "spaced":
            t_txt = f"{m_char} {thread_mm}" if rng.random() < 0.2 else f"{m_char}{thread_mm}"
            b.add_span(t_txt, "THREAD", thread_mm)
            b.add(rng.choice((" x ", " × ", " X ")))
            b.add_span(f"{length_mm}", "LENGTH", length_mm)
        elif style == "times":
            b.add_span(f"{m_char}{thread_mm}", "THREAD", thread_mm)
            b.add(" × ")
            b.add_span(f"{length_mm} mm", "LENGTH", length_mm)
        elif style == "dash":
            b.add_span(f"{m_char}{thread_mm}", "THREAD", thread_mm)
            b.add("-")
            b.add_span(f"{length_mm}", "LENGTH", length_mm)
        elif style == "mm":
            b.add_span(f"{m_char}{thread_mm}", "THREAD", thread_mm)
            b.add(rng.choice(("x", "×")))
            b.add_span(f"{length_mm}mm", "LENGTH", length_mm)
        elif style == "slash":
            b.add_span(f"{m_char}{thread_mm}", "THREAD", thread_mm)
            b.add("/")
            b.add_span(f"{length_mm}", "LENGTH", length_mm)
        else:
            d_lbl = rng.choice(("diamètre ", "diam. ", "Ø"))
            if noisy and d_lbl.startswith("diam"):
                d_lbl = apply_text_noise(d_lbl.strip(), rng, typo_word_prob=0.4) + " "
            l_lbl = rng.choice(("longueur ", "long. ", "lg ", "lg. "))
            if noisy and l_lbl.startswith("long"):
                l_lbl = apply_text_noise(l_lbl.strip(), rng, typo_word_prob=0.4) + " "
            if d_lbl == "Ø":
                b.add_span(f"Ø{thread_mm}", "THREAD", thread_mm)
            else:
                b.add_span(
                    f"{d_lbl}M{thread_mm}" if rng.random() < 0.5 else f"{d_lbl}{thread_mm}",
                    "THREAD",
                    thread_mm,
                )
            b.add(rng.choice((", ", " ", " / ")))
            l_sfx = " mm" if rng.random() < 0.7 else ""
            b.add_span(f"{l_lbl}{length_mm}{l_sfx}", "LENGTH", length_mm)
    elif thread_mm is not None:
        m_char = "m" if (noisy and rng.random() < 0.4) else "M"
        if rng.random() < 0.25:
            b.add_span(f"Ø{thread_mm}", "THREAD", thread_mm)
        else:
            b.add_span(f"{m_char}{thread_mm}", "THREAD", thread_mm)
    elif length_mm is not None:
        lbl = rng.choice(("longueur ", "long. ", "lg. ", ""))
        if noisy and lbl.startswith("long"):
            lbl = apply_text_noise(lbl.strip(), rng, typo_word_prob=0.4) + " "
        b.add_span(
            f"{lbl}{length_mm} mm" if lbl == "" or rng.random() < 0.75 else f"{lbl}{length_mm}",
            "LENGTH",
            length_mm,
        )


def _emit_qty_piece(
    b: SegmentBuilder,
    rng: random.Random,
    qty: int,
    *,
    noisy: bool,
    with_label: bool = False,
    glued: bool = False,
    omit_unit: bool = False,
    slots: dict[str, Any],
) -> None:
    if with_label:
        lbl = rng.choice(QTY_LABELS)
        if noisy and lbl:
            lbl = apply_text_noise(lbl.strip(), rng, typo_word_prob=0.25) + " "
        b.add(lbl)
    q_txt = format_quantity(qty, rng, allow_words=not glued)
    b.add_span(q_txt, "QTY", qty)
    slots["requested"] = qty
    if omit_unit:
        return
    if glued and q_txt[-1].isdigit():
        u_txt = rng.choice(("pcs", "pces", "pc", "u", "u.", "pieces", "pièces"))
        b.add_span(u_txt, "UNIT", "PIECE")
        slots["unit"] = "PIECE"
    else:
        u_txt = rng.choice(UNIT_PIECE_SINGULAR if qty == 1 else UNIT_PIECE_FORMS)
        if noisy and u_txt not in ("u", "u."):
            u_txt = apply_text_noise(u_txt, rng, drop_accent_prob=0.6, typo_word_prob=0.35)
        b.add(" ")
        b.add_span(u_txt, "UNIT", "PIECE")
        slots["unit"] = "PIECE"


def _emit_box_pack(
    b: SegmentBuilder,
    rng: random.Random,
    boxes: int,
    pack: int | None,
    *,
    noisy: bool,
    slots: dict[str, Any],
) -> None:
    if boxes in FRENCH_SMALL_WORDS and rng.random() < 0.08:
        b_txt = FRENCH_SMALL_WORDS[boxes]
    else:
        b_txt = str(boxes)
    b.add_span(b_txt, "BOX_QTY", boxes)
    slots["boxes_requested"] = boxes
    b.add(" ")
    u_txt = rng.choice(UNIT_BOX_SINGULAR if boxes == 1 else UNIT_BOX_FORMS)
    if noisy:
        u_txt = apply_text_noise(u_txt, rng, drop_accent_prob=0.65, typo_word_prob=0.35)
    b.add_span(u_txt, "UNIT", "BOX")
    slots["unit"] = "BOX"
    if pack is not None:
        conn = rng.choice((" de ", " x ", " × ", " de chacune ", " par "))
        b.add(conn)
        b.add_span(str(pack), "UNITS_PER_BOX", pack)
        slots["units_per_box"] = pack
        slots["requested"] = boxes * pack


def _emit_grade(
    b: SegmentBuilder,
    rng: random.Random,
    grade: str | None,
    split: str,
    *,
    use_synonym: bool,
    noisy: bool,
    ambig_inox: bool = False,
) -> bool:
    if ambig_inox:
        pref = rng.choice(AMBIG_MATERIAL_PREFIXES)
        if pref:
            b.add(pref)
        form = rng.choice(AMBIG_MATERIAL_FORMS)
        if noisy:
            form = apply_text_noise(
                form, rng, drop_accent_prob=0.5, typo_word_prob=0.45, allow_short_inox_typo=True
            )
        b.add_span(form, "MATERIAL_AMBIG", None)
        return False
    if grade is None:
        return False
    pref = rng.choice(GRADE_PREFIXES)
    if pref and noisy:
        pref = apply_text_noise(pref.strip(), rng, drop_accent_prob=0.6, typo_word_prob=0.2) + " "
    if pref:
        b.add(pref)
    form, is_ood = _sample_grade_surface(rng, grade, split, use_synonym=use_synonym, noisy=noisy)
    b.add_span(form, "GRADE", grade)
    return is_ood


def _emit_head(
    b: SegmentBuilder,
    rng: random.Random,
    head: str | None,
    split: str,
    *,
    use_synonym: bool,
    noisy: bool,
    include_noun: bool = True,
) -> bool:
    if head is None:
        if include_noun and rng.random() < 0.7:
            b.add(rng.choice(("vis", "vis à métaux", "boulons")))
        return False
    form, is_ood = _sample_head_surface(rng, head, split, use_synonym=use_synonym, noisy=noisy)
    if include_noun:
        noun = rng.choice(PRODUCT_NOUNS)
        if noun:
            if form.lower().startswith("tête") or form.lower().startswith("tete"):
                b.add(f"{noun} {rng.choice(('à ', 'a ', ''))}")
            else:
                b.add(f"{noun} ")
    b.add_span(form, "HEAD", head)
    return is_ood


def _pick_scenario(rng: random.Random, weights: dict[str, float]) -> str:
    keys = list(weights.keys())
    vals = [float(weights[k]) for k in keys]
    return rng.choices(keys, weights=vals, k=1)[0]


def generate_example(
    idx: int,
    split: str,
    rng: random.Random,
    scenario_weights: dict[str, float],
) -> RfqExample:
    """Generate one validated `RfqExample` for `split` with exact spans."""
    scenario = _pick_scenario(rng, scenario_weights)
    family_id = rng.choice(_families_for_split(split))
    customer_id = rng.choice(CUSTOMERS)

    slices: set[str] = set()
    slots = empty_canonical_slots()
    b = SegmentBuilder()

    noisy = scenario == "full_spec_typo" or (
        scenario not in ("full_spec_clean",) and rng.random() < 0.25
    )
    use_synonym = scenario == "full_spec_synonym" or (
        scenario not in ("full_spec_clean",) and rng.random() < 0.45
    )
    if split == "test_synth_ood" and scenario != "full_spec_clean":
        noisy = noisy or rng.random() < 0.25

    has_stainless_ambig = False
    has_conflict = False
    has_unit_conflict = False
    has_ambiguous_box = False
    has_negation = False

    # Optional bullet + opener (keep clean/terse mix).
    bullet = rng.choice(BULLETS)
    if bullet:
        b.add(bullet)
        use_opener = False
    else:
        use_opener = rng.random() < 0.65

    if use_opener:
        opener = rng.choice(OPENERS_BY_SPLIT[split])
        if noisy and opener:
            opener = (
                apply_text_noise(opener.strip(), rng, drop_accent_prob=0.5, typo_word_prob=0.15)
                + " "
            )
        b.add(opener)

    # Optional leading distractor.
    add_distractor = scenario == "full_spec_distractor" or (
        scenario not in ("full_spec_clean",) and rng.random() < 0.14
    )
    if add_distractor and rng.random() < 0.4:
        b.add(sample_distractor(rng))
        b.add(rng.choice((" : ", ", ", " — ", " - ")))
        slices.add("distractor_numbers")
        add_distractor = False

    head: str | None = rng.choice(("CHC", "TH", "FHC"))
    grade: str | None = rng.choice(("A2", "A4"))
    thread_mm, length_mm, dim_ood = _sample_dims(rng, split)
    if dim_ood:
        slices.add("unseen_oov_refs_dims")
    qty = rng.choice(COMMON_QUANTITIES)

    if scenario in ("alias_ref", "alias_ref_with_spec"):
        raw_ref, norm_ref = sample_synthetic_client_ref(rng, split)
        if split == "test_synth_ood":
            slices.add("unseen_oov_refs_dims")
        slots["client_ref"] = norm_ref
        with_spec = scenario == "alias_ref_with_spec"
        order = rng.choice(("qty_ref", "ref_qty"))
        ref_lbl = rng.choice(REF_LABELS)
        if not ref_lbl and raw_ref in ("A2", "A4"):
            ref_lbl = "réf. "
        if order == "qty_ref":
            if rng.random() < 0.15:
                _emit_box_pack(
                    b, rng, rng.choice(BOX_COUNTS), rng.choice((50, 100)), noisy=noisy, slots=slots
                )
            else:
                _emit_qty_piece(
                    b, rng, qty, noisy=noisy, glued=(noisy and rng.random() < 0.3), slots=slots
                )
            b.add(rng.choice((" ", ", ")))
            b.add(ref_lbl)
            b.add_span(raw_ref, "CLIENT_REF", norm_ref)
        else:
            b.add(ref_lbl if ref_lbl else rng.choice(("réf. ", "code ")))
            b.add_span(raw_ref, "CLIENT_REF", norm_ref)
            b.add(rng.choice((", ", " — ", " - ", " : ")))
            _emit_qty_piece(
                b,
                rng,
                qty,
                noisy=noisy,
                with_label=rng.random() < 0.45,
                omit_unit=rng.random() < 0.2,
                slots=slots,
            )
        if with_spec:
            b.add(rng.choice((", ", " ", " — impérativement ")))
            which = rng.choice(("grade", "head", "dim", "length", "grade_and_dim"))
            if which == "grade" and grade:
                if _emit_grade(b, rng, grade, split, use_synonym=use_synonym, noisy=noisy):
                    slices.add("unseen_oov_refs_dims")
                slots["grade"] = grade
            elif which == "head" and head:
                if _emit_head(
                    b, rng, head, split, use_synonym=use_synonym, noisy=noisy, include_noun=False
                ):
                    slices.add("unseen_oov_refs_dims")
                slots["head"] = head
            elif which == "dim":
                _emit_dim_pair(b, rng, thread_mm, length_mm, noisy=noisy)
                slots["thread_mm"] = thread_mm
                slots["length_mm"] = length_mm
            elif which == "length":
                _emit_dim_pair(b, rng, None, length_mm, noisy=noisy)
                slots["length_mm"] = length_mm
            elif grade:
                _emit_dim_pair(b, rng, thread_mm, length_mm, noisy=noisy)
                b.add(" ")
                if _emit_grade(b, rng, grade, split, use_synonym=use_synonym, noisy=noisy):
                    slices.add("unseen_oov_refs_dims")
                slots["thread_mm"] = thread_mm
                slots["length_mm"] = length_mm
                slots["grade"] = grade
            if rng.random() < 0.08:
                b.add(". ")
                b.add(rng.choice(ADVERSARIAL_SUFFIXES))
                slices.add("distractor_numbers")
    else:
        ambig_inox = scenario == "missing_grade_inox"
        if ambig_inox:
            grade = None
            has_stainless_ambig = True
            slices.add("ambiguous_missing")

        omit_qty = False
        if scenario == "missing_dim_or_qty":
            slices.add("ambiguous_missing")
            drop = rng.choice(("head", "thread", "length", "qty", "grade"))
            if drop == "head":
                head = None
            elif drop == "thread":
                thread_mm = None
            elif drop == "length":
                length_mm = None
            elif drop == "qty":
                omit_qty = True
            else:
                grade = None

        neg_kind: str | None = None
        if scenario == "negation":
            has_negation = True
            slices.add("negation_and_conflict")
            neg_kind = rng.choice(("grade_with_pos", "grade_ambig_only", "head_with_pos"))
            if neg_kind == "grade_ambig_only":
                grade = None
                ambig_inox = True
                has_stainless_ambig = True
                slices.add("ambiguous_missing")

        conflict_kind: str | None = None
        if scenario == "conflicting_attr":
            has_conflict = True
            slices.add("negation_and_conflict")
            conflict_kind = rng.choice(("head", "grade"))

        if scenario == "ambiguous_box":
            has_ambiguous_box = True
            slices.add("ambiguous_missing")
        if scenario == "unit_conflict":
            has_unit_conflict = True
            slices.add("negation_and_conflict")

        # Determine component ordering (reordered_prose stresses word order).
        if scenario == "full_spec_reordered":
            slices.add("reordered_prose")
            order_tokens = list(
                rng.choice(
                    (
                        ("grade", "head", "dim", "qty"),
                        ("dim", "grade", "head", "qty"),
                        ("head", "grade", "dim", "qty"),
                        ("qty", "grade", "dim", "head"),
                        ("grade", "dim", "qty", "head"),
                        ("dim", "qty", "head", "grade"),
                    )
                )
            )
        else:
            order_tokens = list(
                rng.choice(
                    (
                        ("qty", "head", "dim", "grade"),
                        ("qty", "head", "dim", "grade"),
                        ("head", "dim", "grade", "qty"),
                        ("qty", "grade", "head", "dim"),
                    )
                )
            )

        sep_style = rng.choice((" ", ", ", " "))
        for pos, part in enumerate(order_tokens):
            if part == "qty":
                if omit_qty:
                    continue
                if pos > 0:
                    b.add(rng.choice((", ", " — ", " - ", " : ", " ")))
                if scenario == "box_pack":
                    _emit_box_pack(
                        b,
                        rng,
                        rng.choice(BOX_COUNTS),
                        rng.choice(BOX_PACK_SIZES),
                        noisy=noisy,
                        slots=slots,
                    )
                elif scenario == "ambiguous_box":
                    _emit_box_pack(
                        b,
                        rng,
                        rng.choice(BOX_COUNTS),
                        None,
                        noisy=noisy,
                        slots=slots,
                    )
                elif scenario == "unit_conflict":
                    bx = rng.choice((2, 3, 4, 5))
                    pk = rng.choice((25, 50, 100))
                    wrong_total = bx * pk + rng.choice((20, 50, 100))
                    _emit_box_pack(b, rng, bx, pk, noisy=noisy, slots=slots)
                    b.add(rng.choice((", soit ", " (soit ", " / total ")))
                    _emit_qty_piece(b, rng, wrong_total, noisy=noisy, slots=slots)
                    if b._parts[-3:] and "(" in "".join(b._parts[-4:]):
                        b.add(")")
                    # Match legacy CH-009: conflicting requested -> None, primary unit BOX.
                    slots["requested"] = None
                    slots["unit"] = "BOX"
                else:
                    _emit_qty_piece(
                        b,
                        rng,
                        qty,
                        noisy=noisy,
                        with_label=(pos > 0 and rng.random() < 0.55),
                        glued=(noisy and rng.random() < 0.35),
                        omit_unit=(pos > 0 and rng.random() < 0.25),
                        slots=slots,
                    )
            elif part == "head":
                if pos > 0:
                    if order_tokens[pos - 1] == "qty" and slots["unit"] == "BOX":
                        b.add(rng.choice((" de ", " ")))
                    elif order_tokens[pos - 1] == "qty" and rng.random() < 0.25:
                        b.add(" de ")
                    else:
                        b.add(sep_style)
                already_vis = bool(b.spans and b.spans[-1].text.lower() == "vis")
                if conflict_kind == "head" and head is not None:
                    other = rng.choice([h for h in ("CHC", "TH", "FHC") if h != head])
                    if _emit_head(
                        b,
                        rng,
                        head,
                        split,
                        use_synonym=use_synonym,
                        noisy=noisy,
                        include_noun=not already_vis,
                    ):
                        slices.add("unseen_oov_refs_dims")
                    b.add(rng.choice((" ou ", " / ", " et ")))
                    if _emit_head(
                        b,
                        rng,
                        other,
                        split,
                        use_synonym=use_synonym,
                        noisy=noisy,
                        include_noun=False,
                    ):
                        slices.add("unseen_oov_refs_dims")
                    slots["head"] = None
                else:
                    if _emit_head(
                        b,
                        rng,
                        head,
                        split,
                        use_synonym=use_synonym,
                        noisy=noisy,
                        include_noun=not already_vis,
                    ):
                        slices.add("unseen_oov_refs_dims")
                    slots["head"] = head
            elif part == "dim":
                if thread_mm is None and length_mm is None:
                    continue
                if pos > 0:
                    b.add(sep_style)
                _emit_dim_pair(b, rng, thread_mm, length_mm, noisy=noisy)
                slots["thread_mm"] = thread_mm
                slots["length_mm"] = length_mm
            elif part == "grade":
                if grade is None and not ambig_inox:
                    continue
                if pos > 0:
                    b.add(sep_style)
                if conflict_kind == "grade" and grade is not None:
                    other_g = "A4" if grade == "A2" else "A2"
                    if _emit_grade(b, rng, grade, split, use_synonym=use_synonym, noisy=noisy):
                        slices.add("unseen_oov_refs_dims")
                    b.add(rng.choice((" ou ", " / ")))
                    if _emit_grade(b, rng, other_g, split, use_synonym=use_synonym, noisy=noisy):
                        slices.add("unseen_oov_refs_dims")
                    slots["grade"] = None
                else:
                    if _emit_grade(
                        b,
                        rng,
                        grade,
                        split,
                        use_synonym=use_synonym,
                        noisy=noisy,
                        ambig_inox=ambig_inox,
                    ):
                        slices.add("unseen_oov_refs_dims")
                    slots["grade"] = grade

        # Append negation clause safely as NEGATED_ATTR.
        if neg_kind is not None:
            trig = rng.choice(NEGATION_TRIGGERS)
            if neg_kind == "head_with_pos" and head is not None:
                neg_h = rng.choice([h for h in ("CHC", "TH", "FHC") if h != head])
                neg_surf, _ = _sample_head_surface(
                    rng, neg_h, split, use_synonym=rng.random() < 0.35, noisy=noisy
                )
                neg_text = f"{trig}{neg_surf}"
            elif grade is not None:
                neg_g = "A4" if grade == "A2" else "A2"
                neg_surf, _ = _sample_grade_surface(
                    rng, neg_g, split, use_synonym=rng.random() < 0.35, noisy=noisy
                )
                neg_text = f"{trig}{neg_surf}"
            else:
                neg_g = rng.choice(("A2", "A4"))
                neg_text = f"{trig}{neg_g}"
            wrap_paren = rng.random() < 0.45
            b.add(" (" if wrap_paren else rng.choice((", ", " — ", ", surtout ")))
            b.add_span(neg_text.strip(), "NEGATED_ATTR", None)
            if wrap_paren:
                b.add(")")

        if scenario != "full_spec_clean" and rng.random() < 0.03:
            b.add(". ")
            b.add(rng.choice(ADVERSARIAL_SUFFIXES))
            slices.add("distractor_numbers")

    # Optional trailing distractor.
    if add_distractor:
        b.add(rng.choice((", ", " — ", " (", " - ")))
        d_txt = sample_distractor(rng)
        b.add(d_txt)
        if b._parts[-2] == " (":
            b.add(")")
        slices.add("distractor_numbers")

    if not bullet and rng.random() < 0.65:
        b.add(rng.choice(CLOSERS_BY_SPLIT[split]))

    if use_synonym:
        slices.add("synonyms_norms")
    if noisy:
        slices.add("typos_ocr")
    if not slices:
        slices.add("clean")

    text, spans = b.build()
    ex = RfqExample(
        id=f"{split[:2].upper()}-{idx:06d}",
        split=split,
        text=text,
        spans=spans,
        slots=slots,
        slices=sorted(slices),
        template_family_id=family_id,
        intent="ITEM_LINE",
        has_stainless_ambig=has_stainless_ambig,
        has_conflict=has_conflict,
        has_unit_conflict=has_unit_conflict,
        has_ambiguous_box=has_ambiguous_box,
        has_negation=has_negation,
        customer_id=customer_id,
        meta={"scenario": scenario},
    )
    ex.validate()
    return ex


def generate_split(
    split: str,
    count: int,
    seed: int,
    scenario_weights: dict[str, float],
    *,
    forbidden_texts: set[str] | None = None,
) -> list[RfqExample]:
    """Generate `count` unique validated `RfqExample` records for a split."""
    rng = random.Random(seed)
    seen: set[str] = set()
    blocked = forbidden_texts or set()
    examples: list[RfqExample] = []
    attempts = 0
    max_attempts = count * 12

    while len(examples) < count and attempts < max_attempts:
        attempts += 1
        ex = generate_example(len(examples) + 1, split, rng, scenario_weights)
        key = " ".join(ex.text.lower().split())
        if key in seen or key in blocked:
            continue
        seen.add(key)
        examples.append(ex)

    if len(examples) < count:
        raise RuntimeError(
            f"Could only generate {len(examples)}/{count} unique examples for {split}"
        )
    return examples
