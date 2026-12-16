"""Add erp_exports ledger and mock_erp_records simulated destination store.

Revision ID: 0005_erp_exports
Revises: 0004_reviews_consents_and_quotes
Create Date: 2026-12-16 12:10:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_erp_exports"
down_revision: str | None = "0004_reviews_consents_and_quotes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "erp_exports",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("quote_id", sa.Integer(), nullable=False),
        sa.Column("quote_version", sa.Integer(), nullable=False),
        sa.Column("target", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("payload_json", JSON_TYPE, nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="PENDING"),
        sa.Column("remote_id", sa.String(length=128), nullable=True),
        sa.Column("remote_state", sa.String(length=32), nullable=True),
        sa.Column("remote_snapshot_json", JSON_TYPE, nullable=True),
        sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quote_version >= 1", name="ck_erp_exports_positive_quote_version"),
        sa.CheckConstraint(
            "status IN ('PENDING', 'SUCCEEDED', 'FAILED', 'UNKNOWN')",
            name="ck_erp_exports_valid_status",
        ),
        sa.CheckConstraint("target IN ('mock_erp', 'odoo')", name="ck_erp_exports_valid_target"),
        sa.ForeignKeyConstraint(
            ["quote_id"], ["quotes.id"], name="fk_erp_exports_quote_id_quotes", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_erp_exports"),
        sa.UniqueConstraint("target", "idempotency_key", name="uq_erp_exports_target_key"),
    )
    op.create_index(
        "uq_erp_exports_target_quote_active",
        "erp_exports",
        ["target", "quote_id"],
        unique=True,
        sqlite_where=sa.text("status IN ('PENDING', 'SUCCEEDED', 'UNKNOWN')"),
        postgresql_where=sa.text("status IN ('PENDING', 'SUCCEEDED', 'UNKNOWN')"),
    )

    op.create_table(
        "mock_erp_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("remote_id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("partner_ref", sa.String(length=64), nullable=False),
        sa.Column("external_reference", sa.String(length=128), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="EUR"),
        sa.Column("state", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("total_cents", sa.Integer(), nullable=False),
        sa.Column("payload_json", JSON_TYPE, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("currency = 'EUR'", name="ck_mock_erp_records_eur_only"),
        sa.CheckConstraint("state = 'draft'", name="ck_mock_erp_records_draft_only"),
        sa.CheckConstraint("total_cents > 0", name="ck_mock_erp_records_positive_total_cents"),
        sa.PrimaryKeyConstraint("id", name="pk_mock_erp_records"),
        sa.UniqueConstraint("idempotency_key", name="uq_mock_erp_records_idempotency_key"),
        sa.UniqueConstraint("remote_id", name="uq_mock_erp_records_remote_id"),
    )


def downgrade() -> None:
    op.drop_table("mock_erp_records")
    op.drop_index("uq_erp_exports_target_quote_active", table_name="erp_exports")
    op.drop_table("erp_exports")
