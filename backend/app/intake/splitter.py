from __future__ import annotations

import re

MAX_DEMO_LINES = 50
_LINE_BREAK_RE = re.compile(r"\r\n|\r|\n")


def split_raw_text(raw_text: str) -> list[str]:
    """Split pasted text into non-empty numbered lines without dropping difficult text."""
    lines = [part.strip() for part in _LINE_BREAK_RE.split(raw_text) if part.strip()]
    if not lines:
        raise ValueError("RFQ text contains no non-empty lines.")
    if len(lines) > MAX_DEMO_LINES:
        raise ValueError(f"RFQ exceeds maximum of {MAX_DEMO_LINES} lines (got {len(lines)}).")
    return lines
