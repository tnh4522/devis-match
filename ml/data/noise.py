"""Deterministic character-level noise injector for realistic French RFQ text.

Crucial invariant: NEVER mutates numeric digits inside quantitative fields
(e.g. `20` stays `20`), and NEVER adds leading/trailing whitespace, so character
spans composed by `SegmentBuilder` stay 100% aligned and label-noise-free.
"""

from __future__ import annotations

import random
import unicodedata

# Approximate AZERTY adjacent keys (common in France) + a few QWERTY neighbors.
_ADJACENT_KEYS: dict[str, str] = {
    "a": "zqs",
    "z": "aes",
    "e": "zrd",
    "r": "etf",
    "t": "ryg",
    "y": "tuh",
    "u": "yij",
    "i": "uok",
    "o": "ipl",
    "p": "om",
    "q": "asw",
    "s": "qdzx",
    "d": "sfec",
    "f": "dgrv",
    "g": "fhtb",
    "h": "gjyn",
    "j": "hkun",
    "k": "jli",
    "l": "kmo",
    "m": "lp",
    "w": "xs",
    "x": "wcd",
    "c": "xvf",
    "v": "cbg",
    "b": "vnh",
    "n": "bhj",
}

_OCR_SUBS: dict[str, str] = {
    "o": "0",
    "l": "1",
    "i": "1",
    "O": "0",
}

# Known frequent French fastener typos so models see realistic variants too.
_COMMON_TYPOS: dict[str, tuple[str, ...]] = {
    "cylindrique": ("cylindriqe", "cylindrik", "cylindrque", "cilindrique", "cylindriq"),
    "hexagonale": ("hexagnale", "hexagonnale", "exagonale", "hexagoanle", "héxagonale"),
    "fraisée": ("fraisee", "fraisé", "fraise", "fraissée", "frasée"),
    "creux": ("creu", "crex", "creus"),
    "tête": ("tete", "tètes", "ttêe"),
    "pièces": ("pieces", "piéces", "peices", "pièce", "pece"),
    "boîtes": ("boites", "boîttes", "boitte", "biotes"),
    "inoxydable": ("inoxidable", "inoxydabe", "inoxyadble", "in0xydable"),
    "inox": ("in0x", "innox", "iox"),
    "longueur": ("longeur", "longuer", "longueure"),
    "diamètre": ("diametre", "diamétre", "diamtre"),
}


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _corrupt_word(word: str, rng: random.Random) -> str:
    low = word.lower()
    if low in _COMMON_TYPOS and rng.random() < 0.65:
        rep = rng.choice(_COMMON_TYPOS[low])
        if word.isupper():
            return rep.upper()
        if word[0].isupper():
            return rep[0].upper() + rep[1:]
        return rep

    # Only mutate pure alphabetic words of length >= 5 so short codes stay intelligible.
    if len(word) < 5 or not word.isalpha():
        return word

    op = rng.choice(("delete", "swap", "sub", "dup", "ocr"))
    idx = rng.randint(1, len(word) - 2)
    if op == "delete":
        return word[:idx] + word[idx + 1 :]
    if op == "swap":
        return word[:idx] + word[idx + 1] + word[idx] + word[idx + 2 :]
    if op == "dup":
        return word[:idx] + word[idx] + word[idx:]
    if op == "ocr":
        ch = word[idx]
        if ch in _OCR_SUBS:
            return word[:idx] + _OCR_SUBS[ch] + word[idx + 1 :]
        return word[:idx] + word[idx + 1 :]
    # sub
    ch = word[idx].lower()
    neighbors = _ADJACENT_KEYS.get(ch)
    if not neighbors:
        return word[:idx] + word[idx + 1 :]
    rep_ch = rng.choice(neighbors)
    if word[idx].isupper():
        rep_ch = rep_ch.upper()
    return word[:idx] + rep_ch + word[idx + 1 :]


def apply_text_noise(
    text: str,
    rng: random.Random,
    *,
    drop_accent_prob: float = 0.55,
    typo_word_prob: float = 0.35,
    case_jitter_prob: float = 0.25,
    allow_short_inox_typo: bool = False,
) -> str:
    """Apply realistic French typing/OCR noise while preserving outer whitespace."""
    if not text:
        return text
    out = text
    if rng.random() < drop_accent_prob:
        out = strip_accents(out)

    parts = out.split(" ")
    mutated: list[str] = []
    for part in parts:
        # Keep trailing punctuation untouched during typo lookup.
        core = part.rstrip(".,;:!?")
        suffix = part[len(core) :]
        if core.lower() == "inox" and not allow_short_inox_typo:
            mutated.append(part)
        elif rng.random() < typo_word_prob:
            mutated.append(_corrupt_word(core, rng) + suffix)
        else:
            mutated.append(part)
    out = " ".join(mutated)

    if rng.random() < case_jitter_prob:
        mode = rng.choice(("lower", "upper"))
        out = out.lower() if mode == "lower" else out.upper()

    return out


def apply_case_only(text: str, rng: random.Random, prob: float = 0.22) -> str:
    """Safe casing jitter for short technical codes (`CHC` -> `chc`, `M6` -> `m6`)."""
    if rng.random() >= prob:
        return text
    return rng.choice((text.lower(), text.upper()))
