"""Add AI telemetry columns to match_runs and ranking/AI trace columns to line_decisions.

Revision ID: 0003_ai_telemetry_and_ranking
Revises: 0002_rfq_and_match_tables
Create Date: 2026-12-16 11:42:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_ai_telemetry_and_ranking"
down_revision: str | None = "0002_rfq_and_match_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.add_column(
        "match_runs",
        sa.Column("ai_mode", sa.String(length=16), nullable=False, server_default="off"),
    )
    op.add_column("match_runs", sa.Column("model_name", sa.String(length=64), nullable=True))
    op.add_column("match_runs", sa.Column("prompt_version", sa.String(length=32), nullable=True))
    op.add_column(
        "match_runs",
        sa.Column("ai_calls_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "match_runs",
        sa.Column("ai_real_calls_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "match_runs",
        sa.Column("ai_errors_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "match_runs",
        sa.Column("ai_input_tokens", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "match_runs",
        sa.Column("ai_output_tokens", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "match_runs",
        sa.Column("ai_total_tokens", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "match_runs",
        sa.Column("ai_estimated_cost_usd", sa.Float(), nullable=True),
    )

    op.add_column(
        "line_decisions",
        sa.Column(
            "rejected_candidates_json",
            JSON_TYPE,
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )
    op.add_column(
        "line_decisions",
        sa.Column(
            "ai_suggestions_json",
            JSON_TYPE,
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )
    op.add_column(
        "line_decisions",
        sa.Column("ai_trace_json", JSON_TYPE, nullable=True),
    )


def downgrade() -> None:
    op.drop_column("line_decisions", "ai_trace_json")
    op.drop_column("line_decisions", "ai_suggestions_json")
    op.drop_column("line_decisions", "rejected_candidates_json")

    op.drop_column("match_runs", "ai_estimated_cost_usd")
    op.drop_column("match_runs", "ai_total_tokens")
    op.drop_column("match_runs", "ai_output_tokens")
    op.drop_column("match_runs", "ai_input_tokens")
    op.drop_column("match_runs", "ai_errors_count")
    op.drop_column("match_runs", "ai_real_calls_count")
    op.drop_column("match_runs", "ai_calls_count")
    op.drop_column("match_runs", "prompt_version")
    op.drop_column("match_runs", "model_name")
    op.drop_column("match_runs", "ai_mode")
