"""Rule-based French attribute extraction with verbatim source-span provenance.

Extraction order deliberately consumes dimensions, client references, head types,
and stainless grades *before* quantities so numbers like M6, 20 mm, V-17, A4, or
'6 pans creux' are never mistaken for order quantities.
"""

from __future__ import annotations

import re

from app.extraction.normalize import NormalizedText, normalize_french_text
from app.extraction.schemas import (
    ExtractedField,
    ExtractionMethod,
    ExtractionResult,
    InvalidQuantity,
)

# Longest phrases first so canonical full names win over short tokens.
HEAD_DICTIONARY: tuple[tuple[str, str], ...] = (
    ("tete cylindrique a six pans creux", "CHC"),
    ("tete cylindrique six pans creux", "CHC"),
    ("tete cylindrique a 6 pans creux", "CHC"),
    ("tete cylindrique 6 pans creux", "CHC"),
    ("tete cylindrique creuse", "CHC"),
    ("tete fraisee a six pans creux", "FHC"),
    ("tete fraisee six pans creux", "FHC"),
    ("tete fraisee a 6 pans creux", "FHC"),
    ("tete fraisee 6 pans creux", "FHC"),
    ("tete hexagonale", "TH"),
    ("chc", "CHC"),
    ("fhc", "FHC"),
    ("th", "TH"),
)

_HEAD_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(rf"\b{re.escape(phrase)}\b"), code) for phrase, code in HEAD_DICTIONARY
)

# Standalone "6 pans" phrase (not a quantity).
_SIX_PANS_RE = re.compile(r"\b(?:six|6)\s+pans(?:\s+creux)?\b")

# Dimensions: M6x20, M6 × 20 mm, M5-25.
_DIM_COMBINED_RE = re.compile(r"\bm\s*(\d{1,2})\s*(?:x|-)\s*(\d{1,3})\s*(?:mm)?\b")
_THREAD_ONLY_RE = re.compile(
    r"\b(?:m\s*(\d{1,2})|(?:diametre|diam\.?)\s*[:=]?\s*m?\s*(\d{1,2})(?:\s*mm)?)\b"
)
_DIAM_SYMBOL_RE = re.compile(r"ø\s*(\d{1,2})(?:\s*mm)?\b")
_LENGTH_LABEL_RE = re.compile(
    r"\b(?:(?:longueur|long\.?|lg\.?)\s*[:=]?\s*(\d{1,3})(?:\s*mm)?|l\s*[:=]\s*(\d{1,3})(?:\s*mm)?)\b"
)
_LENGTH_MM_RE = re.compile(r"\b(\d{1,3})\s*mm\b")

# Client references:
# 1) Explicit cue word ("réf. V-17", "code B-04", "Notre code K-12", "réf. V17").
_REF_CUED_RE = re.compile(
    r"\b(?:ref\.?|reference|code(?:\s+client)?|art\.?|article)\s*[:#]?\s*"
    r"([a-z]{1,3}\s*-\s*\d{1,4}(?:-[a-z0-9]+)?|[a-z]{1,3}\d{2,4})\b"
)
# 2) Bare short reference ("B-04", "K-12", "V-17") after dimensions are masked.
_REF_BARE_RE = re.compile(r"(?<![a-z0-9])([a-z]{1,2}-\d{2,4})(?![a-z0-9])")

# Stainless steel grade (never infer A2 from bare "inox").
_GRADE_RE = re.compile(r"\b(?:inox\s+)?(a2|a4)\b")
_INOX_RE = re.compile(r"\binox(?:ydable)?\b")

# French integer: supports spaces for exact 3-digit thousands groups (e.g. "1 000", "12 500")
# and also catches plain digits including "0".
_POS_INT_FR = r"(?:[1-9]\d{0,2}(?: \d{3})+|\d+)"

# Quantities (box-based, piece-based, keyword-based).
_BOX_WITH_PACK_RE = re.compile(
    rf"(?<!\d)(-?)({_POS_INT_FR})\s*boites?\s*(?:de|x)\s*(-?)(\d+)\b"
)
_BOX_ONLY_RE = re.compile(rf"(?<!\d)(-?)({_POS_INT_FR})\s*boites?\b")
_PIECE_AFTER_RE = re.compile(
    rf"(?<!\d)(-?)({_POS_INT_FR})\s*(pieces?|pces?|pcs|pc|unites?|vis)\b\.?"
)
_QTY_BEFORE_RE = re.compile(
    rf"\b(?:quantite|qte|qt|qty)\s*[:=]?\s*(-?)({_POS_INT_FR})\b"
)
_ANY_NUMBER_RE = re.compile(rf"(?<!\d)(-?)({_POS_INT_FR})(?!\d)")
_WORD_TOKEN_RE = re.compile(r"[a-z]{2,}")

_FRENCH_FILLER_WORDS = frozenset(
    {
        "bonjour",
        "bonsoir",
        "salut",
        "merci",
        "cordialement",
        "de",
        "du",
        "des",
        "la",
        "le",
        "les",
        "un",
        "une",
        "en",
        "au",
        "aux",
        "pour",
        "par",
        "sur",
        "avec",
        "sans",
        "ou",
        "et",
        "soit",
        "svp",
        "il",
        "vous",
        "plait",
        "pouvez",
        "pourriez",
        "besoin",
        "chiffrer",
        "devis",
        "offre",
        "prix",
        "tarif",
        "demande",
        "demander",
        "priere",
        "indiquer",
        "proposer",
        "faire",
        "souhaitee",
        "souhaite",
        "souhaitez",
        "voudrais",
        "voudrions",
        "faut",
        "nous",
        "notre",
        "votre",
        "vos",
        "me",
        "mon",
        "ma",
        "mes",
        "quelle",
        "quel",
        "quelles",
        "quels",
        "est",
        "sont",
        "imperativement",
        "urgence",
        "urgent",
        "rapidement",
        "vis",
        "inox",
        "inoxydable",
        "ref",
        "reference",
        "code",
        "client",
        "article",
        "art",
        "piece",
        "pieces",
        "pce",
        "pces",
        "pc",
        "pcs",
        "unite",
        "unites",
        "boite",
        "boites",
        "quantite",
        "qte",
        "qt",
        "qty",
        "longueur",
        "long",
        "lg",
        "diametre",
        "diam",
        "mm",
        "ht",
        "eur",
        "euro",
        "euros",
        "bien",
        "vouloir",
        "envoyer",
        "transmettre",
        "donner",
        "commande",
        "commander",
        "ligne",
        "ce",
        "cette",
        "ces",
        "d",
        "l",
        "s",
    }
)

_TRUE_MINUS_CHARS = frozenset({"-", "−"})


def _mask_span(buf: list[str], start: int, end: int) -> None:
    for idx in range(start, end):
        if buf[idx] != "\n":
            buf[idx] = " "


def _is_true_negative(nt: NormalizedText, sign: str, match_start: int, num_start: int) -> bool:
    """Distinguish '-50' from typographic em-dash separator '— 300'."""
    if sign != "-":
        return False
    if num_start != match_start + 1:
        return False
    orig_sign_idx = nt.char_starts[match_start]
    orig_num_idx = nt.char_starts[num_start]
    if orig_num_idx != orig_sign_idx + 1:
        return False
    if nt.original[orig_sign_idx] not in _TRUE_MINUS_CHARS:
        return False
    # Ignore hyphens directly glued to a preceding alphanumeric word (e.g. "foo-50").
    return not (orig_sign_idx > 0 and nt.original[orig_sign_idx - 1].isalnum())


def _parse_signed_int(
    nt: NormalizedText, sign: str, digits: str, m_start: int, d_start: int
) -> tuple[int, int]:
    """Return (signed_value, effective_norm_start)."""
    magnitude = int(digits.replace(" ", ""))
    if _is_true_negative(nt, sign, m_start, d_start):
        return -magnitude, m_start
    return magnitude, d_start


def _make_field(
    nt: NormalizedText,
    value,
    norm_start: int,
    norm_end: int,
    method: ExtractionMethod,
) -> ExtractedField:
    src, orig_start, orig_end = nt.original_slice(norm_start, norm_end)
    return ExtractedField(
        value=value,
        source_text=src,
        start=orig_start,
        end=orig_end,
        method=method,
    )


def _record_unique(
    current: ExtractedField | None,
    conflicts: list[ExtractedField],
    candidate: ExtractedField,
) -> ExtractedField | None:
    if current is None and not conflicts:
        return candidate
    if current is not None and current.value == candidate.value:
        return current
    if current is not None:
        conflicts.append(current)
    if all(c.value != candidate.value for c in conflicts):
        conflicts.append(candidate)
    return None


def extract_line_attributes(request_fr: str) -> ExtractionResult:
    """Extract attributes and quantities from a single French RFQ line with source spans."""
    nt = normalize_french_text(request_fr)
    buf = list(nt.normalized)

    result = ExtractionResult(original_text=nt.original, normalized_text=nt.normalized)

    # 1. Head type dictionary (longest first; also consumes "six pans creux" / "6 pans creux").
    for pattern, code in _HEAD_PATTERNS:
        text_now = "".join(buf)
        for match in pattern.finditer(text_now):
            field = _make_field(nt, code, match.start(), match.end(), "dictionary")
            result.head = _record_unique(result.head, result.conflicting_heads, field)
            _mask_span(buf, match.start(), match.end())

    for match in _SIX_PANS_RE.finditer("".join(buf)):
        _mask_span(buf, match.start(), match.end())

    # 2. Combined dimensions (M6x20, M6 × 20 mm, M5-25) BEFORE client refs and quantities.
    for match in _DIM_COMBINED_RE.finditer("".join(buf)):
        t_val = int(match.group(1))
        l_val = int(match.group(2))
        t_field = _make_field(nt, t_val, match.start(), match.end(1), "regex")
        l_field = _make_field(nt, l_val, match.start(2), match.end(), "regex")
        result.thread_mm = _record_unique(result.thread_mm, result.conflicting_threads, t_field)
        result.length_mm = _record_unique(result.length_mm, result.conflicting_lengths, l_field)
        _mask_span(buf, match.start(), match.end())

    # 3. Client references (cued first, then bare short refs like B-04 / K-12).
    refs_found: list[ExtractedField[str]] = []
    for match in _REF_CUED_RE.finditer("".join(buf)):
        ref_raw = nt.original_slice(match.start(1), match.end(1))[0].strip().upper()
        ref_field = _make_field(nt, ref_raw, match.start(1), match.end(1), "regex")
        refs_found.append(ref_field)
        _mask_span(buf, match.start(), match.end())

    for match in _REF_BARE_RE.finditer("".join(buf)):
        ref_raw = nt.original_slice(match.start(1), match.end(1))[0].strip().upper()
        ref_field = _make_field(nt, ref_raw, match.start(1), match.end(1), "regex")
        refs_found.append(ref_field)
        _mask_span(buf, match.start(), match.end())

    if refs_found:
        result.client_ref = refs_found[0]
        seen_norm = {re.sub(r"[\s\-–—−_]+", "", refs_found[0].value)}
        for extra_ref in refs_found[1:]:
            key = re.sub(r"[\s\-–—−_]+", "", extra_ref.value)
            if key not in seen_norm:
                seen_norm.add(key)
                result.extra_client_refs.append(extra_ref)

    # 4. Standalone thread (e.g. "M5") and standalone length (e.g. "longueur 25 mm").
    for match in _DIAM_SYMBOL_RE.finditer("".join(buf)):
        t_val = int(match.group(1))
        t_field = _make_field(nt, t_val, match.start(), match.end(), "regex")
        result.thread_mm = _record_unique(result.thread_mm, result.conflicting_threads, t_field)
        _mask_span(buf, match.start(), match.end())

    for match in _THREAD_ONLY_RE.finditer("".join(buf)):
        digits = match.group(1) or match.group(2)
        t_val = int(digits)
        t_field = _make_field(nt, t_val, match.start(), match.end(), "regex")
        result.thread_mm = _record_unique(result.thread_mm, result.conflicting_threads, t_field)
        _mask_span(buf, match.start(), match.end())

    for match in _LENGTH_LABEL_RE.finditer("".join(buf)):
        digits = match.group(1) or match.group(2)
        l_val = int(digits)
        l_field = _make_field(nt, l_val, match.start(), match.end(), "regex")
        result.length_mm = _record_unique(result.length_mm, result.conflicting_lengths, l_field)
        _mask_span(buf, match.start(), match.end())

    for match in _LENGTH_MM_RE.finditer("".join(buf)):
        l_val = int(match.group(1))
        l_field = _make_field(nt, l_val, match.start(), match.end(), "regex")
        result.length_mm = _record_unique(result.length_mm, result.conflicting_lengths, l_field)
        _mask_span(buf, match.start(), match.end())

    # 5. Stainless grade (A2 / A4). Bare "inox" never implies A2.
    for match in _GRADE_RE.finditer("".join(buf)):
        grade_val = match.group(1).upper()
        if "inox" in match.group(0):
            result.stainless_mentioned = True
        g_field = _make_field(nt, grade_val, match.start(), match.end(), "regex")
        result.grade = _record_unique(result.grade, result.conflicting_grades, g_field)
        _mask_span(buf, match.start(), match.end())

    if _INOX_RE.search("".join(buf)):
        result.stainless_mentioned = True

    # 6. Quantities: box expressions first ("4 boîtes de 50"), then bare boxes, then pieces.
    box_totals: list[ExtractedField[int]] = []
    for match in _BOX_WITH_PACK_RE.finditer("".join(buf)):
        n_boxes, n_start = _parse_signed_int(
            nt, match.group(1), match.group(2), match.start(1), match.start(2)
        )
        per_box, p_start = _parse_signed_int(
            nt, match.group(3), match.group(4), match.start(3), match.start(4)
        )
        eff_start = n_start
        src, o_start, o_end = nt.original_slice(eff_start, match.end())
        if n_boxes <= 0:
            result.invalid_quantities.append(
                InvalidQuantity(
                    raw_value=n_boxes,
                    source_text=src,
                    start=o_start,
                    end=o_end,
                    reason="box_count_must_be_positive",
                )
            )
            _mask_span(buf, eff_start, match.end())
            continue
        if per_box <= 0:
            p_src, po_s, po_e = nt.original_slice(p_start, match.end(4))
            result.invalid_quantities.append(
                InvalidQuantity(
                    raw_value=per_box,
                    source_text=p_src,
                    start=po_s,
                    end=po_e,
                    reason="units_per_box_must_be_positive",
                )
            )
            _mask_span(buf, eff_start, match.end())
            continue

        total_pcs = n_boxes * per_box
        b_field = _make_field(nt, n_boxes, eff_start, match.end(2), "regex")
        u_field = _make_field(nt, per_box, p_start, match.end(4), "regex")
        tot_field = _make_field(nt, total_pcs, eff_start, match.end(), "computed_from_boxes")
        if result.boxes_requested is None:
            result.boxes_requested = b_field
            result.units_per_box = u_field
            result.unit = _make_field(nt, "box_with_pack", eff_start, match.end(), "regex")
        box_totals.append(tot_field)
        _mask_span(buf, eff_start, match.end())

    for match in _BOX_ONLY_RE.finditer("".join(buf)):
        n_boxes, n_start = _parse_signed_int(
            nt, match.group(1), match.group(2), match.start(1), match.start(2)
        )
        src, o_start, o_end = nt.original_slice(n_start, match.end())
        if n_boxes <= 0:
            result.invalid_quantities.append(
                InvalidQuantity(
                    raw_value=n_boxes,
                    source_text=src,
                    start=o_start,
                    end=o_end,
                    reason="box_count_must_be_positive",
                )
            )
        else:
            if result.boxes_requested is None:
                result.boxes_requested = _make_field(nt, n_boxes, n_start, match.end(2), "regex")
                result.unit = _make_field(nt, "box", n_start, match.end(), "regex")
                result.ambiguous_box_unit = True
            elif result.boxes_requested.value != n_boxes:
                result.unit_conflict = True
                result.unit_conflict_detail = (
                    f"Conflicting box counts: {result.boxes_requested.value} vs {n_boxes}"
                )
        _mask_span(buf, n_start, match.end())

    piece_mentions: list[ExtractedField[int]] = []
    for match in _PIECE_AFTER_RE.finditer("".join(buf)):
        qty, q_start = _parse_signed_int(
            nt, match.group(1), match.group(2), match.start(1), match.start(2)
        )
        src, o_start, o_end = nt.original_slice(q_start, match.end())
        if qty <= 0:
            result.invalid_quantities.append(
                InvalidQuantity(
                    raw_value=qty,
                    source_text=src,
                    start=o_start,
                    end=o_end,
                    reason="quantity_must_be_positive",
                )
            )
        else:
            piece_mentions.append(_make_field(nt, qty, q_start, match.end(), "regex"))
        _mask_span(buf, q_start, match.end())

    for match in _QTY_BEFORE_RE.finditer("".join(buf)):
        qty, q_start = _parse_signed_int(
            nt, match.group(1), match.group(2), match.start(1), match.start(2)
        )
        eff_start = match.start()
        src, o_start, o_end = nt.original_slice(eff_start, match.end())
        if qty <= 0:
            result.invalid_quantities.append(
                InvalidQuantity(
                    raw_value=qty,
                    source_text=src,
                    start=o_start,
                    end=o_end,
                    reason="quantity_must_be_positive",
                )
            )
        else:
            piece_mentions.append(_make_field(nt, qty, eff_start, match.end(), "regex"))
        _mask_span(buf, min(eff_start, q_start), match.end())

    # Catch any remaining standalone zero/negative numbers (e.g. "V-17, -20" or "V-17, 0").
    for match in _ANY_NUMBER_RE.finditer("".join(buf)):
        val, v_start = _parse_signed_int(
            nt, match.group(1), match.group(2), match.start(1), match.start(2)
        )
        src, o_start, o_end = nt.original_slice(v_start, match.end())
        if val <= 0 and not box_totals and not piece_mentions:
            result.invalid_quantities.append(
                InvalidQuantity(
                    raw_value=val,
                    source_text=src,
                    start=o_start,
                    end=o_end,
                    reason="quantity_must_be_positive",
                )
            )
        else:
            result.unparsed_numeric_tokens.append(
                {"value": val, "source_text": src, "start": o_start, "end": o_end}
            )

    # Reconcile box-derived totals and explicit piece counts.
    all_totals = [*box_totals, *piece_mentions]
    if len(all_totals) == 1:
        result.requested = all_totals[0]
        if result.unit is None:
            result.unit = ExtractedField(
                value="piece",
                source_text=all_totals[0].source_text,
                start=all_totals[0].start,
                end=all_totals[0].end,
                method="regex",
            )
        # If bare "3 boîtes" was paired with an explicit piece count, verify divisibility later.
        if result.ambiguous_box_unit and piece_mentions and result.boxes_requested is not None:
            result.ambiguous_box_unit = False
    elif len(all_totals) > 1:
        unique_vals = {m.value for m in all_totals}
        if len(unique_vals) == 1:
            result.requested = all_totals[0]
            if result.unit is None:
                result.unit = ExtractedField(
                    value="piece",
                    source_text=all_totals[0].source_text,
                    start=all_totals[0].start,
                    end=all_totals[0].end,
                    method="regex",
                )
        else:
            result.unit_conflict = True
            summary = " vs ".join(f"{m.value} ({m.source_text!r})" for m in all_totals)
            result.unit_conflict_detail = f"Conflicting quantities in same line: {summary}"
            result.requested = None

    # Record remaining non-filler word tokens for AI gating (never leak filler/stopwords).
    leftover = [
        tok for tok in _WORD_TOKEN_RE.findall("".join(buf)) if tok not in _FRENCH_FILLER_WORDS
    ]
    result.unparsed_tokens = leftover

    return result
