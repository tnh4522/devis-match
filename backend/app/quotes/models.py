from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.catalog.models import CatalogVersion, Customer, utcnow
from app.db.base import Base

if TYPE_CHECKING:
    from app.intake.models import LineDecision, Rfq, RfqLine

JSON_TYPE = JSON().with_variant(JSONB(), "postgresql")


class Quote(Base):
    __tablename__ = "quotes"
    __table_args__ = (
        UniqueConstraint("rfq_id", "version", name="uq_quotes_rfq_version"),
        CheckConstraint("version >= 1", name="positive_version"),
        CheckConstraint("rfq_version >= 1", name="positive_rfq_version"),
        CheckConstraint(
            "status IN ('PENDING_APPROVAL', 'APPROVED', 'SUPERSEDED', 'REJECTED')",
            name="valid_status",
        ),
        CheckConstraint("currency = 'EUR'", name="eur_only"),
        CheckConstraint("total_boxes > 0", name="positive_total_boxes"),
        CheckConstraint("total_pieces > 0", name="positive_total_pieces"),
        CheckConstraint("total_cents > 0", name="positive_total_cents"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    quote_number: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    rfq_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("rfqs.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    rfq_version: Mapped[int] = mapped_column(Integer, nullable=False)
    customer_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    customer_display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    catalog_version_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("catalog_versions.id", ondelete="RESTRICT"), nullable=False
    )
    catalog_version_code: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING_APPROVAL")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR")
    total_boxes: Mapped[int] = mapped_column(Integer, nullable=False)
    total_pieces: Mapped[int] = mapped_column(Integer, nullable=False)
    total_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    approved_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Internal-only note; strictly excluded from customer Excel exports.
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    rfq: Mapped[Rfq] = relationship(back_populates="quotes")
    customer: Mapped[Customer] = relationship()
    catalog_version: Mapped[CatalogVersion] = relationship()
    lines: Mapped[list[QuoteLine]] = relationship(
        back_populates="quote",
        cascade="all, delete-orphan",
        order_by="QuoteLine.line_no.asc()",
    )


class ReviewEvent(Base):
    """Strictly append-only audit log for reviews, pack consents, and quote lifecycle."""

    __tablename__ = "review_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ("
            "'LINE_REVIEW_UPDATED', 'LINE_SKU_OVERRIDDEN', "
            "'PACK_CONSENT_ACCEPTED', 'PACK_CONSENT_REJECTED', 'PACK_CONSENT_INVALIDATED', "
            "'QUOTE_CREATED', 'QUOTE_APPROVED', 'QUOTE_SUPERSEDED', 'QUOTE_REJECTED'"
            ")",
            name="valid_event_type",
        ),
        CheckConstraint("actor_role IN ('sales', 'approver', 'system')", name="valid_actor_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rfq_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("rfqs.id", ondelete="CASCADE"), nullable=False
    )
    rfq_line_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("rfq_lines.id", ondelete="CASCADE"), nullable=True
    )
    quote_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("quotes.id", ondelete="CASCADE"), nullable=True
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    consent_source: Mapped[str | None] = mapped_column(String(200), nullable=True)
    consented_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    consented_sku: Mapped[str | None] = mapped_column(String(64), nullable=True)
    consented_price_cents_box: Mapped[int | None] = mapped_column(Integer, nullable=True)
    consented_total_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    consented_line_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    consented_catalog_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class QuoteLine(Base):
    __tablename__ = "quote_lines"
    __table_args__ = (
        UniqueConstraint("quote_id", "line_no", name="uq_quote_lines_quote_line_no"),
        CheckConstraint("line_no >= 1", name="positive_line_no"),
        CheckConstraint("requested_qty > 0", name="positive_requested_qty"),
        CheckConstraint("pack_qty > 0", name="positive_pack_qty"),
        CheckConstraint("boxes > 0", name="positive_boxes"),
        CheckConstraint("delivered_qty > 0", name="positive_delivered_qty"),
        CheckConstraint("price_cents_box > 0", name="positive_price_cents_box"),
        CheckConstraint("total_cents > 0", name="positive_total_cents"),
        CheckConstraint("currency = 'EUR'", name="eur_only"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    quote_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("quotes.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    rfq_line_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("rfq_lines.id", ondelete="RESTRICT"), nullable=False
    )
    source_decision_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("line_decisions.id", ondelete="RESTRICT"), nullable=False
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    name_fr: Mapped[str] = mapped_column(String(300), nullable=False)
    client_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    requested_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    pack_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    boxes: Mapped[int] = mapped_column(Integer, nullable=False)
    delivered_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    price_cents_box: Mapped[int] = mapped_column(Integer, nullable=False)
    total_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR")
    pack_consent_event_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("review_events.id", ondelete="SET NULL"), nullable=True
    )

    quote: Mapped[Quote] = relationship(back_populates="lines")
    rfq_line: Mapped[RfqLine] = relationship()
    source_decision: Mapped[LineDecision] = relationship()
