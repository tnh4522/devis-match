from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class CatalogVersion(Base):
    __tablename__ = "catalog_versions"
    __table_args__ = (
        Index(
            "uq_catalog_versions_single_active",
            "is_active",
            unique=True,
            postgresql_where=text("is_active IS TRUE"),
            sqlite_where=text("is_active = 1"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    products: Mapped[list["Product"]] = relationship(
        back_populates="catalog_version", cascade="all, delete-orphan"
    )
    aliases: Mapped[list["CustomerAlias"]] = relationship(
        back_populates="catalog_version", cascade="all, delete-orphan"
    )


class CatalogImportRun(Base):
    __tablename__ = "catalog_import_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('SUCCEEDED', 'SKIPPED_NOOP', 'REACTIVATED', 'FAILED')",
            name="valid_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    catalog_version_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("catalog_versions.id", ondelete="SET NULL"), nullable=True
    )
    customers_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    products_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    aliases_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    finished_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    aliases: Mapped[list["CustomerAlias"]] = relationship(back_populates="customer")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("catalog_version_id", "sku", name="uq_products_version_sku"),
        UniqueConstraint(
            "catalog_version_id",
            "head",
            "thread_mm",
            "length_mm",
            "grade",
            name="uq_products_version_spec",
        ),
        CheckConstraint("head IN ('CHC', 'TH', 'FHC')", name="valid_head"),
        CheckConstraint("thread_mm > 0", name="positive_thread_mm"),
        CheckConstraint("length_mm > 0", name="positive_length_mm"),
        CheckConstraint("grade IN ('A2', 'A4')", name="valid_grade"),
        CheckConstraint("pack_qty > 0", name="positive_pack_qty"),
        CheckConstraint("price_cents_box > 0", name="positive_price_cents_box"),
        CheckConstraint("currency = 'EUR'", name="eur_currency_only"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    catalog_version_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("catalog_versions.id", ondelete="CASCADE"), nullable=False
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    name_fr: Mapped[str] = mapped_column(String(300), nullable=False)
    head: Mapped[str] = mapped_column(String(16), nullable=False)
    thread_mm: Mapped[int] = mapped_column(Integer, nullable=False)
    length_mm: Mapped[int] = mapped_column(Integer, nullable=False)
    grade: Mapped[str] = mapped_column(String(16), nullable=False)
    pack_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    price_cents_box: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR")

    catalog_version: Mapped[CatalogVersion] = relationship(back_populates="products")


class CustomerAlias(Base):
    __tablename__ = "customer_aliases"
    __table_args__ = (
        UniqueConstraint(
            "catalog_version_id",
            "customer_id",
            "normalized_ref",
            name="uq_customer_aliases_version_customer_ref",
        ),
        ForeignKeyConstraint(
            ["catalog_version_id", "sku"],
            ["products.catalog_version_id", "products.sku"],
            ondelete="RESTRICT",
            name="fk_customer_aliases_version_sku",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    catalog_version_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("catalog_versions.id", ondelete="CASCADE"), nullable=False
    )
    customer_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    raw_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    normalized_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    catalog_version: Mapped[CatalogVersion] = relationship(back_populates="aliases")
    customer: Mapped[Customer] = relationship(back_populates="aliases")
