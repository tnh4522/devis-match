"""French text normalization with exact character-span back-mapping to original text."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

_MULTIPLY_CHARS = frozenset({"×", "✕", "✖", "*"})
_DASH_CHARS = frozenset({"-", "–", "—", "−", "‑", "‒"})
_APOSTROPHE_CHARS = frozenset({"'", "’", "‘", "`"})
_LIGATURES = {"œ": "oe", "Œ": "oe", "æ": "ae", "Æ": "ae"}


@dataclass(frozen=True)
class NormalizedText:
    original: str
    normalized: str
    char_starts: tuple[int, ...]
    char_ends: tuple[int, ...]

    def original_span(self, norm_start: int, norm_end: int) -> tuple[int, int]:
        if norm_start < 0 or norm_end > len(self.normalized) or norm_start >= norm_end:
            raise ValueError(
                f"Invalid normalized span ({norm_start}, {norm_end}) "
                f"for length {len(self.normalized)}"
            )
        return self.char_starts[norm_start], self.char_ends[norm_end - 1]

    def original_slice(self, norm_start: int, norm_end: int) -> tuple[str, int, int]:
        orig_start, orig_end = self.original_span(norm_start, norm_end)
        return self.original[orig_start:orig_end], orig_start, orig_end


def normalize_french_text(original: str) -> NormalizedText:
    """Normalize accents, spaces, multiply signs, and dashes while keeping exact span mapping."""
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []

    for orig_idx, ch in enumerate(original):
        if unicodedata.combining(ch):
            if ends:
                ends[-1] = orig_idx + 1
            continue

        if ch in _LIGATURES:
            replacement = _LIGATURES[ch]
        elif ch.isspace():
            replacement = " "
        elif ch in _MULTIPLY_CHARS:
            replacement = "x"
        elif ch in _DASH_CHARS:
            replacement = "-"
        elif ch in _APOSTROPHE_CHARS:
            replacement = "'"
        else:
            decomposed = unicodedata.normalize("NFKD", ch)
            stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
            replacement = stripped.lower()

        if not replacement:
            continue

        for out_ch in replacement:
            if out_ch == " " and chars and chars[-1] == " ":
                ends[-1] = orig_idx + 1
                continue
            chars.append(out_ch)
            starts.append(orig_idx)
            ends.append(orig_idx + 1)

    return NormalizedText(
        original=original,
        normalized="".join(chars),
        char_starts=tuple(starts),
        char_ends=tuple(ends),
    )
