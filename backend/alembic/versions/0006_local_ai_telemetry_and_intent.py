"""Replace legacy token/cost telemetry with local AI model metadata and line intent.

Revision ID: 0006_local_ai_telemetry_and_intent
Revises: 0005_erp_exports
Create Date: 2026-12-16 18:38:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_local_ai_telemetry_and_intent"
down_revision: str | None = "0005_erp_exports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("match_runs") as batch:
        batch.add_column(sa.Column("model_family", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("model_artifact_sha256", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("calibration_version", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("total_inference_ms", sa.Float(), nullable=True))
        batch.add_column(
            sa.Column("abstained_fields_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch.drop_column("ai_input_tokens")
        batch.drop_column("ai_output_tokens")
        batch.drop_column("ai_total_tokens")
        batch.drop_column("ai_estimated_cost_usd")

    with op.batch_alter_table("rfq_lines") as batch:
        batch.add_column(
            sa.Column(
                "line_intent",
                sa.String(length=24),
                nullable=False,
                server_default="ITEM_LINE",
            )
        )
        batch.add_column(sa.Column("intent_confidence", sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("rfq_lines") as batch:
        batch.drop_column("intent_confidence")
        batch.drop_column("line_intent")

    with op.batch_alter_table("match_runs") as batch:
        batch.add_column(sa.Column("ai_estimated_cost_usd", sa.Float(), nullable=True))
        batch.add_column(
            sa.Column("ai_total_tokens", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column("ai_output_tokens", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column("ai_input_tokens", sa.Integer(), nullable=False, server_default="0")
        )
        batch.drop_column("abstained_fields_count")
        batch.drop_column("total_inference_ms")
        batch.drop_column("calibration_version")
        batch.drop_column("model_artifact_sha256")
        batch.drop_column("model_family")
