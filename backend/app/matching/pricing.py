from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

PricedRoute = Literal["DRAFT", "PACK_REVIEW"]


@dataclass(frozen=True)
class BoxPricing:
    requested: int
    pack_qty: int
    boxes: int
    proposed: int
    extra: int
    price_cents_box: int
    total_cents: int
    currency: Literal["EUR"]
    route: PricedRoute


def compute_box_pricing(
    *,
    requested: int,
    pack_qty: int,
    price_cents_box: int,
) -> BoxPricing:
    """Compute whole-box quantity and EUR HT total in exact integer cents."""
    for name, value in (
        ("requested", requested),
        ("pack_qty", pack_qty),
        ("price_cents_box", price_cents_box),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name} must be a positive integer")
        if value <= 0:
            raise ValueError(f"{name} must be strictly positive, got {value}")

    boxes = (requested + pack_qty - 1) // pack_qty
    proposed = boxes * pack_qty
    extra = proposed - requested
    total_cents = boxes * price_cents_box
    route: PricedRoute = "DRAFT" if extra == 0 else "PACK_REVIEW"
    return BoxPricing(
        requested=requested,
        pack_qty=pack_qty,
        boxes=boxes,
        proposed=proposed,
        extra=extra,
        price_cents_box=price_cents_box,
        total_cents=total_cents,
        currency="EUR",
        route=route,
    )
