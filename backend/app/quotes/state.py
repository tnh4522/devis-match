"""Shared read-only state evaluation for pack consents and active-catalog drift."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.catalog.models import CatalogVersion, Product
from app.catalog.repository import get_active_catalog_version
from app.intake.models import LineDecision, RfqLine
from app.quotes.models import Quote, ReviewEvent
from app.quotes.schemas import CatalogDriftItem, ConsentStatus

CONSENT_EVENT_TYPES = (
    "PACK_CONSENT_ACCEPTED",
    "PACK_CONSENT_REJECTED",
    "PACK_CONSENT_INVALIDATED",
)


@dataclass(frozen=True)
class LineConsentState:
    status: ConsentStatus
    consented_qty: int | None = None
    consent_source: str | None = None
    event_id: int | None = None
    invalidation_reason: str | None = None


def load_active_product_map(
    session: Session,
) -> tuple[CatalogVersion | None, dict[str, Product]]:
    active = get_active_catalog_version(session)
    if active is None:
        return None, {}
    products = session.scalars(
        select(Product).where(Product.catalog_version_id == active.id)
    ).all()
    return active, {p.sku: p for p in products}


def latest_consent_event(session: Session, rfq_line_id: int) -> ReviewEvent | None:
    stmt = (
        select(ReviewEvent)
        .where(
            ReviewEvent.rfq_line_id == rfq_line_id,
            ReviewEvent.event_type.in_(CONSENT_EVENT_TYPES),
        )
        .order_by(desc(ReviewEvent.id))
        .limit(1)
    )
    return session.scalar(stmt)


def get_line_consent_state(
    session: Session,
    *,
    line: RfqLine,
    decision: LineDecision | None,
    active_products: dict[str, Product],
) -> LineConsentState:
    """Derive current pack-consent validity strictly from append-only review_events."""
    event = latest_consent_event(session, line.id)
    if event is None:
        return LineConsentState(status="NONE")
    if event.event_type == "PACK_CONSENT_REJECTED":
        return LineConsentState(
            status="REJECTED",
            consented_qty=event.consented_qty,
            consent_source=event.consent_source,
            event_id=event.id,
        )
    if event.event_type == "PACK_CONSENT_INVALIDATED":
        return LineConsentState(
            status="INVALIDATED",
            consented_qty=event.consented_qty,
            consent_source=event.consent_source,
            event_id=event.id,
            invalidation_reason=event.reason,
        )

    # Event is PACK_CONSENT_ACCEPTED — verify every binding invariant.
    if decision is None or decision.route != "PACK_REVIEW" or decision.sku is None:
        return LineConsentState(
            status="INVALIDATED",
            event_id=event.id,
            invalidation_reason="Line is no longer in PACK_REVIEW state.",
        )
    if event.consented_line_version != line.version:
        return LineConsentState(
            status="INVALIDATED",
            event_id=event.id,
            invalidation_reason="Line was edited after consent was recorded.",
        )
    if (
        event.consented_sku != decision.sku
        or event.consented_qty != decision.proposed
        or event.consented_price_cents_box != decision.price_cents_box
        or event.consented_total_cents != decision.total_cents
    ):
        return LineConsentState(
            status="INVALIDATED",
            event_id=event.id,
            invalidation_reason="SKU, proposed quantity, or price changed after consent.",
        )

    active_prod = active_products.get(decision.sku)
    if active_prod is None:
        return LineConsentState(
            status="INVALIDATED",
            event_id=event.id,
            invalidation_reason=f"SKU {decision.sku} is no longer in the active catalog.",
        )
    if (
        active_prod.pack_qty != decision.pack_qty
        or active_prod.price_cents_box != decision.price_cents_box
    ):
        return LineConsentState(
            status="INVALIDATED",
            event_id=event.id,
            invalidation_reason="Active catalog price or pack size changed after consent.",
        )

    return LineConsentState(
        status="ACCEPTED",
        consented_qty=event.consented_qty,
        consent_source=event.consent_source,
        event_id=event.id,
    )


def find_quote_catalog_drift(
    quote: Quote,
    *,
    active_version: CatalogVersion | None,
    active_products: dict[str, Product],
) -> list[CatalogDriftItem]:
    if active_version is None:
        return [
            CatalogDriftItem(
                line_no=0,
                sku="*",
                field="catalog_version",
                snapshot_value=quote.catalog_version_code,
                active_value=None,
                active_catalog_version="none",
            )
        ]
    drift: list[CatalogDriftItem] = []
    for ln in sorted(quote.lines, key=lambda x: x.line_no):
        prod = active_products.get(ln.sku)
        if prod is None:
            drift.append(
                CatalogDriftItem(
                    line_no=ln.line_no,
                    sku=ln.sku,
                    field="sku",
                    snapshot_value=ln.sku,
                    active_value=None,
                    active_catalog_version=active_version.version_code,
                )
            )
            continue
        if prod.pack_qty != ln.pack_qty:
            drift.append(
                CatalogDriftItem(
                    line_no=ln.line_no,
                    sku=ln.sku,
                    field="pack_qty",
                    snapshot_value=ln.pack_qty,
                    active_value=prod.pack_qty,
                    active_catalog_version=active_version.version_code,
                )
            )
        if prod.price_cents_box != ln.price_cents_box:
            drift.append(
                CatalogDriftItem(
                    line_no=ln.line_no,
                    sku=ln.sku,
                    field="price_cents_box",
                    snapshot_value=ln.price_cents_box,
                    active_value=prod.price_cents_box,
                    active_catalog_version=active_version.version_code,
                )
            )
    return drift


def evaluate_quote_exportability(
    quote: Quote,
    *,
    current_rfq_version: int,
    active_version: CatalogVersion | None,
    active_products: dict[str, Product],
) -> tuple[bool, str | None, list[CatalogDriftItem]]:
    drift = find_quote_catalog_drift(
        quote, active_version=active_version, active_products=active_products
    )
    if quote.status != "APPROVED":
        return False, f"Quote status is {quote.status}; approval is required before export.", drift
    if current_rfq_version != quote.rfq_version:
        return (
            False,
            f"RFQ version changed ({quote.rfq_version} -> {current_rfq_version}) after snapshot; "
            "create and approve a new quote version.",
            drift,
        )
    if drift:
        return (
            False,
            "Active catalog price or pack quantity changed since snapshot; "
            "re-analyze and re-approve before export.",
            drift,
        )
    return True, None, []
