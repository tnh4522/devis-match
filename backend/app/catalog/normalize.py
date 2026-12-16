from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

_REF_STRIP_RE = re.compile(r"[\s\-–—−_]+")


def normalize_client_ref(raw_ref: str) -> str:
    """Normalize a customer-specific reference for exact lookup.

    Preserves letters and digits in uppercase ASCII, removing whitespace,
    diacritics, underscores, and dash variants (e.g. 'v-17', 'V 17', 'V–17' -> 'V17').
    """
    if not isinstance(raw_ref, str):
        raise ValueError(f"client_ref must be a string, got {type(raw_ref).__name__}")
    compat = unicodedata.normalize("NFKC", raw_ref)
    decomposed = unicodedata.normalize("NFKD", compat)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = _REF_STRIP_RE.sub("", ascii_only).upper()
    if not cleaned:
        raise ValueError(f"client_ref is empty after normalization: {raw_ref!r}")
    return cleaned


def parse_eur_to_cents(raw: str | int | Decimal, *, field: str = "price_eur_box") -> int:
    """Convert a positive EUR decimal string/Decimal/int into exact integer cents.

    Rejects floats, booleans, blanks, zero/negative values, and sub-cent amounts
    (such as '12.345').
    """
    if isinstance(raw, bool):
        raise ValueError(f"{field}: boolean is not a valid EUR amount")
    if isinstance(raw, float):
        raise ValueError(f"{field}: float inputs are forbidden; pass a decimal string")

    if isinstance(raw, int):
        dec = Decimal(raw)
    elif isinstance(raw, Decimal):
        dec = raw
    elif isinstance(raw, str):
        text = raw.strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
        if not text:
            raise ValueError(f"{field}: missing monetary value")
        try:
            dec = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"{field}: invalid decimal value {raw!r}") from exc
    else:
        raise ValueError(f"{field}: unsupported type {type(raw).__name__}")

    if not dec.is_finite():
        raise ValueError(f"{field}: non-finite value {raw!r}")
    if dec <= 0:
        raise ValueError(f"{field}: must be strictly positive, got {raw!r}")

    cents = dec * Decimal(100)
    if cents != cents.to_integral_value():
        raise ValueError(f"{field}: cannot be represented in exact cents ({raw!r})")
    return int(cents)
