"""Strict gating and verbatim source-grounding verifier for AI-extracted fields.

A model output can be valid JSON conforming to the Pydantic schema while still
being hallucinated, missing a verbatim quote, or failing semantic alignment.
Unverified fields are never merged into deterministic matching; they are stored
separately as reviewer-only suggestions so lines stay safely blocked.
"""

from __future__ import annotations

import re
from typing import Any

from app.catalog.normalize import normalize_client_ref
from app.extraction.ai_schemas import GeminiExtractionPayload, UnverifiedAISuggestion
from app.extraction.normalize import normalize_french_text
from app.extraction.schemas import ExtractedField, ExtractionResult

_METRIC_DIM_RE = re.compile(r"^m\d+-\d+$")
_BOX_PAIR_RE = re.compile(r"\b(\d+)\s*boites?\s*(?:de|x)\s*(\d+)\b")
_INT_TOKEN_RE = re.compile(r"\b(?:[1-9]\d{0,2}(?: \d{3})+|\d+)\b")
_UNIT_WORDS_RE = re.compile(r"\b(?:pieces?|pces?|pcs|pc|unites?|vis|boites?)\b")

_HEAD_TOKENS_EXCLUDE = {
    "CHC": frozenset({"fraisee", "fraise", "hexagonale", "hexagonal", "th", "fhc"}),
    "FHC": frozenset({"cylindrique", "hexagonale", "hexagonal", "th", "chc"}),
    "TH": frozenset({"cylindrique", "fraisee", "fraise", "creux", "chc", "fhc"}),
}


def should_invoke_ai(extraction: ExtractionResult) -> tuple[bool, str]:
    """Decide whether Config C should call the AI extractor on this line."""
    if extraction.invalid_quantities:
        return False, "invalid_quantity_present"
    if extraction.client_ref is not None:
        return False, "client_ref_present_deterministic"
    if extraction.unit_conflict:
        return False, "unit_conflict_present"

    missing_needed = any(
        (
            extraction.head is None,
            extraction.thread_mm is None,
            extraction.length_mm is None,
            extraction.grade is None,
            extraction.requested is None,
        )
    )
    if not missing_needed and not extraction.ambiguous_box_unit:
        return False, "all_fields_already_extracted"

    if extraction.unparsed_tokens or extraction.unparsed_numeric_tokens:
        return True, "unparsed_fragment_with_missing_field"

    return False, "no_unparsed_fragment_to_extract"


def _find_verbatim_span(original_text: str, quote: str) -> tuple[str, int, int] | None:
    if not quote or not quote.strip():
        return None
    idx = original_text.find(quote)
    if idx != -1:
        return original_text[idx : idx + len(quote)], idx, idx + len(quote)
    lower_idx = original_text.lower().find(quote.lower())
    if lower_idx != -1:
        return (
            original_text[lower_idx : lower_idx + len(quote)],
            lower_idx,
            lower_idx + len(quote),
        )
    return None


def _verify_semantic(field: str, value: Any, quote: str) -> tuple[bool, str]:
    norm_q = normalize_french_text(quote).normalized.strip()
    tokens = set(re.findall(r"[a-z0-9]+", norm_q))

    if field == "grade":
        val = str(value).upper()
        if val not in {"A2", "A4"}:
            return False, "unsupported_grade"
        if re.search(rf"\b{val.lower()}\b", norm_q):
            return True, "ok"
        return False, f"quote_does_not_explicitly_state_{val}"

    if field == "head":
        val = str(value).upper()
        if val not in {"CHC", "TH", "FHC"}:
            return False, "unsupported_head"
        if tokens & _HEAD_TOKENS_EXCLUDE[val]:
            return False, "quote_contains_conflicting_head_term"
        if val == "CHC":
            if "chc" in tokens:
                return True, "ok"
            if (
                {"tete", "cylindrique", "pans", "creux"} <= tokens
                and bool({"six", "6"} & tokens)
            ):
                return True, "ok"
            return False, "head_chc_not_verified_by_canonical_terms"
        if val == "FHC":
            if "fhc" in tokens:
                return True, "ok"
            if {"tete", "fraisee", "pans", "creux"} <= tokens and bool({"six", "6"} & tokens):
                return True, "ok"
            return False, "head_fhc_not_verified_by_canonical_terms"
        if val == "TH":
            if "th" in tokens or {"tete", "hexagonale"} <= tokens:
                return True, "ok"
            return False, "head_th_not_verified_by_canonical_terms"

    if field == "thread_mm":
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            return False, "invalid_thread_value"
        if re.search(
            rf"(?:\bm\s*{value}\b|(?:diametre|diam\.?|ø)\s*[:=]?\s*m?\s*{value}\b)",
            norm_q,
        ):
            return True, "ok"
        return False, f"quote_does_not_ground_thread_M{value}"

    if field == "length_mm":
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            return False, "invalid_length_value"
        if re.search(
            rf"(?:\b{value}\s*mm\b|\b(?:longueur|long\.?|lg\.?)\s*[:=]?\s*{value}\b|"
            rf"(?:x|-)\s*{value}\b)",
            norm_q,
        ):
            return True, "ok"
        return False, f"quote_does_not_ground_length_{value}mm"

    if field == "client_ref":
        if not isinstance(value, str) or not value.strip():
            return False, "invalid_client_ref"
        if _METRIC_DIM_RE.match(value.strip().lower()):
            return False, "client_ref_looks_like_metric_dimension"
        try:
            norm_val = normalize_client_ref(value)
        except ValueError:
            return False, "empty_client_ref_after_normalization"
        # Require the normalized reference to match a token inside the quote.
        cand_tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", norm_q)
        for tok in cand_tokens:
            if _METRIC_DIM_RE.match(tok):
                continue
            try:
                if normalize_client_ref(tok) == norm_val:
                    return True, "ok"
            except ValueError:
                continue
        return False, "quote_does_not_ground_client_ref"

    if field == "quantity":
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            return False, "quantity_must_be_positive_int"
        for m in _BOX_PAIR_RE.finditer(norm_q):
            if int(m.group(1)) * int(m.group(2)) == value:
                return True, "ok"
        for m in _INT_TOKEN_RE.finditer(norm_q):
            if int(m.group(0).replace(" ", "")) == value:
                return True, "ok"
        return False, f"quote_does_not_ground_quantity_{value}"

    if field == "units_per_box":
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            return False, "units_per_box_must_be_positive_int"
        if re.search(rf"(?:\b(?:de|x)\s*{value}\b|\b{value}\s*(?:par|/)?\s*boite)", norm_q):
            return True, "ok"
        return False, f"quote_does_not_ground_units_per_box_{value}"

    if field == "unit":
        if not isinstance(value, str) or not value.strip():
            return False, "invalid_unit"
        if _UNIT_WORDS_RE.search(norm_q):
            return True, "ok"
        return False, "quote_does_not_contain_known_unit"

    return False, "unknown_field"


def merge_verified_ai_extraction(
    base: ExtractionResult,
    payload: GeminiExtractionPayload,
) -> tuple[ExtractionResult, list[UnverifiedAISuggestion], list[str]]:
    """Verify each non-null AI field and merge only newly grounded values.

    Returns `(updated_extraction, unverified_suggestions, verified_field_names)`.
    """
    updated = base.model_copy(deep=True)
    suggestions: list[UnverifiedAISuggestion] = []
    verified_names: list[str] = []

    field_pairs = (
        ("client_ref", payload.client_ref, payload.client_ref_quote),
        ("head", payload.head, payload.head_quote),
        ("thread_mm", payload.thread_mm, payload.thread_mm_quote),
        ("length_mm", payload.length_mm, payload.length_mm_quote),
        ("grade", payload.grade, payload.grade_quote),
        ("quantity", payload.quantity, payload.quantity_quote),
        ("unit", payload.unit, payload.unit_quote),
        ("units_per_box", payload.units_per_box, payload.units_per_box_quote),
    )

    for name, value, quote in field_pairs:
        if value is None:
            continue
        if not quote:
            suggestions.append(
                UnverifiedAISuggestion(
                    field=name,
                    proposed_value=value,
                    quote=quote,
                    rejection_reason="missing_verbatim_quote",
                )
            )
            continue

        span = _find_verbatim_span(base.original_text, quote)
        if span is None:
            suggestions.append(
                UnverifiedAISuggestion(
                    field=name,
                    proposed_value=value,
                    quote=quote,
                    rejection_reason="quote_not_found_in_source_text",
                )
            )
            continue

        src, start, end = span
        ok, reason = _verify_semantic(name, value, src)
        if not ok:
            suggestions.append(
                UnverifiedAISuggestion(
                    field=name,
                    proposed_value=value,
                    quote=src,
                    rejection_reason=reason,
                )
            )
            continue

        extracted = ExtractedField(
            value=value.strip().upper() if name in {"client_ref", "head", "grade"} else value,
            source_text=src,
            start=start,
            end=end,
            method="ai_verified",
        )

        # Never silently overwrite a deterministic rule extraction; fill only missing fields.
        if name == "quantity":
            if updated.requested is None:
                updated.requested = extracted
                verified_names.append("requested")
        elif name == "client_ref":
            if updated.client_ref is None:
                updated.client_ref = extracted
                verified_names.append("client_ref")
        elif name == "head":
            if updated.head is None and not updated.conflicting_heads:
                updated.head = extracted
                verified_names.append("head")
        elif name == "thread_mm":
            if updated.thread_mm is None and not updated.conflicting_threads:
                updated.thread_mm = extracted
                verified_names.append("thread_mm")
        elif name == "length_mm":
            if updated.length_mm is None and not updated.conflicting_lengths:
                updated.length_mm = extracted
                verified_names.append("length_mm")
        elif name == "grade":
            if updated.grade is None and not updated.conflicting_grades:
                updated.grade = extracted
                verified_names.append("grade")
        elif name == "unit":
            if updated.unit is None:
                updated.unit = extracted
                verified_names.append("unit")
        elif name == "units_per_box" and updated.units_per_box is None:
            updated.units_per_box = extracted
            verified_names.append("units_per_box")

    return updated, suggestions, verified_names
