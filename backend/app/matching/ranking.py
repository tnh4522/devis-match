"""Post-filter candidate ranking using RapidFuzz.

Ranking is strictly applied *after* deterministic catalog filtering. Even if a
caller supplies a custom scorer that assigns 100.0 to an ineligible SKU, it can
never bypass hard attribute constraints (head, thread_mm, length_mm, grade, or
customer alias) or promote a multi-candidate CLARIFY into DRAFT.
"""

from __future__ import annotations

from collections.abc import Callable

from rapidfuzz import fuzz

from app.catalog.models import Product
from app.extraction.normalize import normalize_french_text

ScorerFn = Callable[[str, Product], float]


def default_rapidfuzz_scorer(query_norm: str, product: Product) -> float:
    candidate_text = normalize_french_text(f"{product.sku} {product.name_fr}").normalized
    set_score = float(fuzz.token_set_ratio(query_norm, candidate_text))
    sort_score = float(fuzz.token_sort_ratio(query_norm, candidate_text))
    return round(0.5 * set_score + 0.5 * sort_score, 2)


def rank_eligible_candidates(
    request_fr: str,
    eligible_products: list[Product],
    *,
    limit: int = 5,
    scorer: ScorerFn | None = None,
) -> list[tuple[Product, float]]:
    """Rank already-filtered products descending by score, then ascending by SKU."""
    query_norm = normalize_french_text(request_fr).normalized
    score_fn = scorer or default_rapidfuzz_scorer
    scored = [
        (product, round(float(score_fn(query_norm, product)), 2))
        for product in eligible_products
    ]
    scored.sort(key=lambda pair: (-pair[1], pair[0].sku))
    return scored[:limit]


def explain_rejected_near_matches(
    all_products: list[Product],
    *,
    head: str | None = None,
    thread_mm: int | None = None,
    length_mm: int | None = None,
    grade: str | None = None,
    limit: int = 3,
) -> list[tuple[Product, list[str]]]:
    """Return the closest excluded SKUs (fewest mismatched attributes) with exact reasons."""
    stated = [
        ("head", head),
        ("thread_mm", thread_mm),
        ("length_mm", length_mm),
        ("grade", grade),
    ]
    active_stated = [(k, v) for k, v in stated if v is not None]
    if not active_stated:
        return []

    near: list[tuple[int, int, str, Product, list[str]]] = []
    for prod in all_products:
        reasons: list[str] = []
        numeric_dist = 0
        for field_name, wanted in active_stated:
            actual = getattr(prod, field_name)
            if actual != wanted:
                reasons.append(f"{field_name}: requested {wanted}, candidate is {actual}")
                if isinstance(wanted, int) and isinstance(actual, int):
                    numeric_dist += abs(wanted - actual)
                else:
                    numeric_dist += 10
        if reasons:
            near.append((len(reasons), numeric_dist, prod.sku, prod, reasons))

    near.sort(key=lambda item: (item[0], item[1], item[2]))
    return [(item[3], item[4]) for item in near[:limit]]
