"""Initial catalog, customer, alias, and import run tables.

Revision ID: 0001_initial_catalog_schema
Revises:
Create Date: 2026-12-16 11:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_catalog_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "catalog_versions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("version_code", sa.String(length=64), nullable=False),
        sa.Column("source_hash", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_catalog_versions"),
        sa.UniqueConstraint("source_hash", name="uq_catalog_versions_source_hash"),
        sa.UniqueConstraint("version_code", name="uq_catalog_versions_version_code"),
    )
    op.create_index(
        "uq_catalog_versions_single_active",
        "catalog_versions",
        ["is_active"],
        unique=True,
        postgresql_where=sa.text("is_active IS TRUE"),
        sqlite_where=sa.text("is_active = 1"),
    )

    op.create_table(
        "catalog_import_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("catalog_version_id", sa.Integer(), nullable=True),
        sa.Column("customers_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("products_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("aliases_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('SUCCEEDED', 'SKIPPED_NOOP', 'REACTIVATED', 'FAILED')",
            name="ck_catalog_import_runs_valid_status",
        ),
        sa.ForeignKeyConstraint(
            ["catalog_version_id"],
            ["catalog_versions.id"],
            name="fk_catalog_import_runs_catalog_version_id_catalog_versions",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_catalog_import_runs"),
    )

    op.create_table(
        "customers",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_customers"),
        sa.UniqueConstraint("display_name", name="uq_customers_display_name"),
    )

    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("catalog_version_id", sa.Integer(), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=False),
        sa.Column("name_fr", sa.String(length=300), nullable=False),
        sa.Column("head", sa.String(length=16), nullable=False),
        sa.Column("thread_mm", sa.Integer(), nullable=False),
        sa.Column("length_mm", sa.Integer(), nullable=False),
        sa.Column("grade", sa.String(length=16), nullable=False),
        sa.Column("pack_qty", sa.Integer(), nullable=False),
        sa.Column("price_cents_box", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="EUR"),
        sa.CheckConstraint("currency = 'EUR'", name="ck_products_eur_currency_only"),
        sa.CheckConstraint("grade IN ('A2', 'A4')", name="ck_products_valid_grade"),
        sa.CheckConstraint("head IN ('CHC', 'TH', 'FHC')", name="ck_products_valid_head"),
        sa.CheckConstraint("length_mm > 0", name="ck_products_positive_length_mm"),
        sa.CheckConstraint("pack_qty > 0", name="ck_products_positive_pack_qty"),
        sa.CheckConstraint("price_cents_box > 0", name="ck_products_positive_price_cents_box"),
        sa.CheckConstraint("thread_mm > 0", name="ck_products_positive_thread_mm"),
        sa.ForeignKeyConstraint(
            ["catalog_version_id"],
            ["catalog_versions.id"],
            name="fk_products_catalog_version_id_catalog_versions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_products"),
        sa.UniqueConstraint(
            "catalog_version_id",
            "head",
            "thread_mm",
            "length_mm",
            "grade",
            name="uq_products_version_spec",
        ),
        sa.UniqueConstraint("catalog_version_id", "sku", name="uq_products_version_sku"),
    )

    op.create_table(
        "customer_aliases",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("catalog_version_id", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("raw_ref", sa.String(length=128), nullable=False),
        sa.Column("normalized_ref", sa.String(length=128), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["catalog_version_id"],
            ["catalog_versions.id"],
            name="fk_customer_aliases_catalog_version_id_catalog_versions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["catalog_version_id", "sku"],
            ["products.catalog_version_id", "products.sku"],
            name="fk_customer_aliases_version_sku",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name="fk_customer_aliases_customer_id_customers",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_customer_aliases"),
        sa.UniqueConstraint(
            "catalog_version_id",
            "customer_id",
            "normalized_ref",
            name="uq_customer_aliases_version_customer_ref",
        ),
    )


def downgrade() -> None:
    op.drop_table("customer_aliases")
    op.drop_table("products")
    op.drop_table("customers")
    op.drop_table("catalog_import_runs")
    op.drop_index("uq_catalog_versions_single_active", table_name="catalog_versions")
    op.drop_table("catalog_versions")
