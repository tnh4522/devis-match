from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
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
    from app.quotes.models import Quote

JSON_TYPE = JSON().with_variant(JSONB(), "postgresql")


class Rfq(Base):
    __tablename__ = "rfqs"
    __table_args__ = (
        CheckConstraint("source IN ('text', 'xlsx', 'api')", name="valid_source"),
        CheckConstraint("version >= 1", name="positive_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    catalog_version_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("catalog_versions.id", ondelete="RESTRICT"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="text")
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    customer: Mapped[Customer] = relationship()
    catalog_version: Mapped[CatalogVersion] = relationship()
    lines: Mapped[list[RfqLine]] = relationship(
        back_populates="rfq",
        cascade="all, delete-orphan",
        order_by="RfqLine.line_no.asc()",
    )
    match_runs: Mapped[list[MatchRun]] = relationship(
        back_populates="rfq",
        cascade="all, delete-orphan",
        order_by="MatchRun.id.asc()",
    )
    quotes: Mapped[list[Quote]] = relationship(
        back_populates="rfq",
        order_by="Quote.version.asc()",
    )


class RfqLine(Base):
    __tablename__ = "rfq_lines"
    __table_args__ = (
        UniqueConstraint("rfq_id", "line_no", name="uq_rfq_lines_rfq_line_no"),
        CheckConstraint("line_no >= 1", name="positive_line_no"),
        CheckConstraint("version >= 1", name="positive_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rfq_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("rfqs.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    request_fr: Mapped[str] = mapped_column(Text, nullable=False)
    line_intent: Mapped[str] = mapped_column(String(24), nullable=False, default="ITEM_LINE")
    intent_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    overrides_json: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    effective_decision_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "line_decisions.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_rfq_lines_effective_decision_id",
        ),
        nullable=True,
    )

    rfq: Mapped[Rfq] = relationship(back_populates="lines")
    effective_decision: Mapped[LineDecision | None] = relationship(
        foreign_keys=[effective_decision_id],
        post_update=True,
    )


class MatchRun(Base):
    __tablename__ = "match_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rfq_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("rfqs.id", ondelete="CASCADE"), nullable=False
    )
    catalog_version_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("catalog_versions.id", ondelete="RESTRICT"), nullable=False
    )
    config_name: Mapped[str] = mapped_column(String(64), nullable=False)
    config_version: Mapped[str] = mapped_column(String(32), nullable=False)
    is_initial: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ai_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="off")
    model_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_family: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model_artifact_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    calibration_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ai_calls_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ai_real_calls_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ai_errors_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_inference_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    abstained_fields_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    rfq: Mapped[Rfq] = relationship(back_populates="match_runs")
    catalog_version: Mapped[CatalogVersion] = relationship()
    decisions: Mapped[list[LineDecision]] = relationship(
        back_populates="match_run",
        cascade="all, delete-orphan",
        order_by="LineDecision.id.asc()",
    )


class LineDecision(Base):
    __tablename__ = "line_decisions"
    __table_args__ = (
        UniqueConstraint("match_run_id", "rfq_line_id", name="uq_line_decisions_run_line"),
        CheckConstraint(
            "route IN ('DRAFT', 'PACK_REVIEW', 'CLARIFY', 'CONFLICT', 'NO_MATCH', "
            "'TECHNICAL_ERROR')",
            name="valid_route",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("match_runs.id", ondelete="CASCADE"), nullable=False
    )
    rfq_line_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("rfq_lines.id", ondelete="CASCADE"), nullable=False
    )
    route: Mapped[str] = mapped_column(String(24), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    client_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sku: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requested: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pack_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    boxes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    proposed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extra: Mapped[int | None] = mapped_column(Integer, nullable=True)
    price_cents_box: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR")
    approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    can_export: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    clarification_question_fr: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON_TYPE, nullable=False)
    candidates_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON_TYPE, nullable=False)
    conflicts_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON_TYPE, nullable=False)
    missing_fields_json: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False)
    rejected_candidates_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )
    ai_suggestions_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )
    ai_trace_json: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    match_run: Mapped[MatchRun] = relationship(back_populates="decisions")
    rfq_line: Mapped[RfqLine] = relationship(foreign_keys=[rfq_line_id])
