"""Create rfqs, rfq_lines, match_runs, and line_decisions tables.

Revision ID: 0002_rfq_and_match_tables
Revises: 0001_initial_catalog_schema
Create Date: 2026-12-16 11:18:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_rfq_and_match_tables"
down_revision: str | None = "0001_initial_catalog_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "rfqs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("catalog_version_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False, server_default="text"),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("source IN ('text', 'xlsx', 'api')", name="ck_rfqs_valid_source"),
        sa.CheckConstraint("version >= 1", name="ck_rfqs_positive_version"),
        sa.ForeignKeyConstraint(
            ["catalog_version_id"],
            ["catalog_versions.id"],
            name="fk_rfqs_catalog_version_id_catalog_versions",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name="fk_rfqs_customer_id_customers",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_rfqs"),
    )

    op.create_table(
        "rfq_lines",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("rfq_id", sa.Integer(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("request_fr", sa.Text(), nullable=False),
        sa.CheckConstraint("line_no >= 1", name="ck_rfq_lines_positive_line_no"),
        sa.ForeignKeyConstraint(
            ["rfq_id"],
            ["rfqs.id"],
            name="fk_rfq_lines_rfq_id_rfqs",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_rfq_lines"),
        sa.UniqueConstraint("rfq_id", "line_no", name="uq_rfq_lines_rfq_line_no"),
    )

    op.create_table(
        "match_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("rfq_id", sa.Integer(), nullable=False),
        sa.Column("catalog_version_id", sa.Integer(), nullable=False),
        sa.Column("config_name", sa.String(length=64), nullable=False),
        sa.Column("config_version", sa.String(length=32), nullable=False),
        sa.Column("is_initial", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["catalog_version_id"],
            ["catalog_versions.id"],
            name="fk_match_runs_catalog_version_id_catalog_versions",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["rfq_id"],
            ["rfqs.id"],
            name="fk_match_runs_rfq_id_rfqs",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_match_runs"),
    )

    op.create_table(
        "line_decisions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("match_run_id", sa.Integer(), nullable=False),
        sa.Column("rfq_line_id", sa.Integer(), nullable=False),
        sa.Column("route", sa.String(length=24), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("client_ref", sa.String(length=128), nullable=True),
        sa.Column("sku", sa.String(length=64), nullable=True),
        sa.Column("requested", sa.Integer(), nullable=True),
        sa.Column("pack_qty", sa.Integer(), nullable=True),
        sa.Column("boxes", sa.Integer(), nullable=True),
        sa.Column("proposed", sa.Integer(), nullable=True),
        sa.Column("extra", sa.Integer(), nullable=True),
        sa.Column("price_cents_box", sa.Integer(), nullable=True),
        sa.Column("total_cents", sa.Integer(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="EUR"),
        sa.Column("approval_required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("can_export", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("clarification_question_fr", sa.Text(), nullable=True),
        sa.Column("evidence_json", JSON_TYPE, nullable=False),
        sa.Column("candidates_json", JSON_TYPE, nullable=False),
        sa.Column("conflicts_json", JSON_TYPE, nullable=False),
        sa.Column("missing_fields_json", JSON_TYPE, nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "route IN ('DRAFT', 'PACK_REVIEW', 'CLARIFY', 'CONFLICT', 'NO_MATCH', "
            "'TECHNICAL_ERROR')",
            name="ck_line_decisions_valid_route",
        ),
        sa.ForeignKeyConstraint(
            ["match_run_id"],
            ["match_runs.id"],
            name="fk_line_decisions_match_run_id_match_runs",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rfq_line_id"],
            ["rfq_lines.id"],
            name="fk_line_decisions_rfq_line_id_rfq_lines",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_line_decisions"),
        sa.UniqueConstraint("match_run_id", "rfq_line_id", name="uq_line_decisions_run_line"),
    )


def downgrade() -> None:
    op.drop_table("line_decisions")
    op.drop_table("match_runs")
    op.drop_table("rfq_lines")
    op.drop_table("rfqs")
