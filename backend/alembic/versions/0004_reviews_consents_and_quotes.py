"""Add line versioning/overrides, quotes, quote_lines, and append-only review_events.

Revision ID: 0004_reviews_consents_and_quotes
Revises: 0003_ai_telemetry_and_ranking
Create Date: 2026-12-16 12:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_reviews_consents_and_quotes"
down_revision: str | None = "0003_ai_telemetry_and_ranking"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "quotes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("quote_number", sa.String(length=40), nullable=False),
        sa.Column("rfq_id", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("rfq_version", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("customer_display_name", sa.String(length=200), nullable=False),
        sa.Column("catalog_version_id", sa.Integer(), nullable=False),
        sa.Column("catalog_version_code", sa.String(length=64), nullable=False),
        sa.Column(
            "status", sa.String(length=24), nullable=False, server_default="PENDING_APPROVAL"
        ),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="EUR"),
        sa.Column("total_boxes", sa.Integer(), nullable=False),
        sa.Column("total_pieces", sa.Integer(), nullable=False),
        sa.Column("total_cents", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_by", sa.String(length=100), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.CheckConstraint("currency = 'EUR'", name="ck_quotes_eur_only"),
        sa.CheckConstraint("rfq_version >= 1", name="ck_quotes_positive_rfq_version"),
        sa.CheckConstraint("total_boxes > 0", name="ck_quotes_positive_total_boxes"),
        sa.CheckConstraint("total_cents > 0", name="ck_quotes_positive_total_cents"),
        sa.CheckConstraint("total_pieces > 0", name="ck_quotes_positive_total_pieces"),
        sa.CheckConstraint("version >= 1", name="ck_quotes_positive_version"),
        sa.CheckConstraint(
            "status IN ('PENDING_APPROVAL', 'APPROVED', 'SUPERSEDED', 'REJECTED')",
            name="ck_quotes_valid_status",
        ),
        sa.ForeignKeyConstraint(
            ["catalog_version_id"],
            ["catalog_versions.id"],
            name="fk_quotes_catalog_version_id_catalog_versions",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name="fk_quotes_customer_id_customers",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["rfq_id"], ["rfqs.id"], name="fk_quotes_rfq_id_rfqs", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_quotes"),
        sa.UniqueConstraint("quote_number", name="uq_quotes_quote_number"),
        sa.UniqueConstraint("rfq_id", "version", name="uq_quotes_rfq_version"),
    )

    op.create_table(
        "review_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("rfq_id", sa.Integer(), nullable=False),
        sa.Column("rfq_line_id", sa.Integer(), nullable=True),
        sa.Column("quote_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("actor", sa.String(length=100), nullable=False),
        sa.Column("actor_role", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("before_json", JSON_TYPE, nullable=True),
        sa.Column("after_json", JSON_TYPE, nullable=True),
        sa.Column("consent_source", sa.String(length=200), nullable=True),
        sa.Column("consented_qty", sa.Integer(), nullable=True),
        sa.Column("consented_sku", sa.String(length=64), nullable=True),
        sa.Column("consented_price_cents_box", sa.Integer(), nullable=True),
        sa.Column("consented_total_cents", sa.Integer(), nullable=True),
        sa.Column("consented_line_version", sa.Integer(), nullable=True),
        sa.Column("consented_catalog_version_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "actor_role IN ('sales', 'approver', 'system')",
            name="ck_review_events_valid_actor_role",
        ),
        sa.CheckConstraint(
            "event_type IN ("
            "'LINE_REVIEW_UPDATED', 'LINE_SKU_OVERRIDDEN', "
            "'PACK_CONSENT_ACCEPTED', 'PACK_CONSENT_REJECTED', 'PACK_CONSENT_INVALIDATED', "
            "'QUOTE_CREATED', 'QUOTE_APPROVED', 'QUOTE_SUPERSEDED', 'QUOTE_REJECTED'"
            ")",
            name="ck_review_events_valid_event_type",
        ),
        sa.ForeignKeyConstraint(
            ["quote_id"], ["quotes.id"], name="fk_review_events_quote_id_quotes", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["rfq_id"], ["rfqs.id"], name="fk_review_events_rfq_id_rfqs", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["rfq_line_id"],
            ["rfq_lines.id"],
            name="fk_review_events_rfq_line_id_rfq_lines",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_review_events"),
    )

    op.create_table(
        "quote_lines",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("quote_id", sa.Integer(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("rfq_line_id", sa.Integer(), nullable=False),
        sa.Column("source_decision_id", sa.Integer(), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=False),
        sa.Column("name_fr", sa.String(length=300), nullable=False),
        sa.Column("client_ref", sa.String(length=128), nullable=True),
        sa.Column("requested_qty", sa.Integer(), nullable=False),
        sa.Column("pack_qty", sa.Integer(), nullable=False),
        sa.Column("boxes", sa.Integer(), nullable=False),
        sa.Column("delivered_qty", sa.Integer(), nullable=False),
        sa.Column("price_cents_box", sa.Integer(), nullable=False),
        sa.Column("total_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="EUR"),
        sa.Column("pack_consent_event_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("boxes > 0", name="ck_quote_lines_positive_boxes"),
        sa.CheckConstraint("currency = 'EUR'", name="ck_quote_lines_eur_only"),
        sa.CheckConstraint("delivered_qty > 0", name="ck_quote_lines_positive_delivered_qty"),
        sa.CheckConstraint("line_no >= 1", name="ck_quote_lines_positive_line_no"),
        sa.CheckConstraint("pack_qty > 0", name="ck_quote_lines_positive_pack_qty"),
        sa.CheckConstraint("price_cents_box > 0", name="ck_quote_lines_positive_price_cents_box"),
        sa.CheckConstraint("requested_qty > 0", name="ck_quote_lines_positive_requested_qty"),
        sa.CheckConstraint("total_cents > 0", name="ck_quote_lines_positive_total_cents"),
        sa.ForeignKeyConstraint(
            ["pack_consent_event_id"],
            ["review_events.id"],
            name="fk_quote_lines_pack_consent_event_id_review_events",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["quote_id"], ["quotes.id"], name="fk_quote_lines_quote_id_quotes", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["rfq_line_id"],
            ["rfq_lines.id"],
            name="fk_quote_lines_rfq_line_id_rfq_lines",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_decision_id"],
            ["line_decisions.id"],
            name="fk_quote_lines_source_decision_id_line_decisions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_quote_lines"),
        sa.UniqueConstraint("quote_id", "line_no", name="uq_quote_lines_quote_line_no"),
    )

    with op.batch_alter_table("rfq_lines") as batch_op:
        batch_op.add_column(
            sa.Column("version", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.add_column(sa.Column("overrides_json", JSON_TYPE, nullable=True))
        batch_op.add_column(sa.Column("effective_decision_id", sa.Integer(), nullable=True))
        batch_op.create_check_constraint("ck_rfq_lines_positive_version", "version >= 1")
        batch_op.create_foreign_key(
            "fk_rfq_lines_effective_decision_id",
            "line_decisions",
            ["effective_decision_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("rfq_lines") as batch_op:
        batch_op.drop_constraint("fk_rfq_lines_effective_decision_id", type_="foreignkey")
        batch_op.drop_constraint("ck_rfq_lines_positive_version", type_="check")
        batch_op.drop_column("effective_decision_id")
        batch_op.drop_column("overrides_json")
        batch_op.drop_column("version")

    op.drop_table("quote_lines")
    op.drop_table("review_events")
    op.drop_table("quotes")
