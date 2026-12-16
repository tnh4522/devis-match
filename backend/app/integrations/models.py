from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.catalog.models import utcnow
from app.db.base import Base

JSON_TYPE = JSON().with_variant(JSONB(), "postgresql")


class ErpExport(Base):
    """Idempotent outbound ERP draft-quote export ledger."""

    __tablename__ = "erp_exports"
    __table_args__ = (
        UniqueConstraint("target", "idempotency_key", name="uq_erp_exports_target_key"),
        Index(
            "uq_erp_exports_target_quote_active",
            "target",
            "quote_id",
            unique=True,
            sqlite_where=text("status IN ('PENDING', 'SUCCEEDED', 'UNKNOWN')"),
            postgresql_where=text("status IN ('PENDING', 'SUCCEEDED', 'UNKNOWN')"),
        ),
        CheckConstraint("target IN ('mock_erp', 'odoo')", name="valid_target"),
        CheckConstraint("quote_version >= 1", name="positive_quote_version"),
        CheckConstraint(
            "status IN ('PENDING', 'SUCCEEDED', 'FAILED', 'UNKNOWN')",
            name="valid_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    quote_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("quotes.id", ondelete="RESTRICT"), nullable=False
    )
    quote_version: Mapped[int] = mapped_column(Integer, nullable=False)
    target: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    remote_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    remote_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    remote_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class MockErpRecord(Base):
    """Simulated remote ERP draft-quotation store (used strictly when ERP_MODE=mock)."""

    __tablename__ = "mock_erp_records"
    __table_args__ = (
        CheckConstraint("currency = 'EUR'", name="eur_only"),
        CheckConstraint("total_cents > 0", name="positive_total_cents"),
        CheckConstraint("state = 'draft'", name="draft_only"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    remote_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    partner_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    external_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR")
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    total_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
