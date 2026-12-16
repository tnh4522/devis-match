from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.models import CatalogVersion, Customer, CustomerAlias, Product
from app.catalog.normalize import normalize_client_ref


def get_active_catalog_version(session: Session) -> CatalogVersion | None:
    stmt = select(CatalogVersion).where(CatalogVersion.is_active.is_(True))
    return session.scalar(stmt)


def get_customer_by_id(session: Session, customer_id: str) -> Customer | None:
    return session.get(Customer, customer_id)


def get_customer_by_name(session: Session, display_name: str) -> Customer | None:
    stmt = select(Customer).where(Customer.display_name == display_name)
    return session.scalar(stmt)


def list_customers(session: Session) -> list[Customer]:
    stmt = select(Customer).order_by(Customer.id.asc())
    return list(session.scalars(stmt).all())


def find_alias(
    session: Session,
    *,
    catalog_version_id: int,
    customer_id: str,
    raw_ref: str,
) -> tuple[CustomerAlias, Product] | None:
    """Resolve a client reference strictly scoped to one customer and catalog version."""
    normalized = normalize_client_ref(raw_ref)
    stmt = (
        select(CustomerAlias, Product)
        .join(
            Product,
            (Product.catalog_version_id == CustomerAlias.catalog_version_id)
            & (Product.sku == CustomerAlias.sku),
        )
        .where(
            CustomerAlias.catalog_version_id == catalog_version_id,
            CustomerAlias.customer_id == customer_id,
            CustomerAlias.normalized_ref == normalized,
        )
    )
    row = session.execute(stmt).first()
    if row is None:
        return None
    return row[0], row[1]


def filter_products(
    session: Session,
    *,
    catalog_version_id: int,
    head: str | None = None,
    thread_mm: int | None = None,
    length_mm: int | None = None,
    grade: str | None = None,
) -> list[Product]:
    stmt = select(Product).where(Product.catalog_version_id == catalog_version_id)
    if head is not None:
        stmt = stmt.where(Product.head == head.upper())
    if thread_mm is not None:
        stmt = stmt.where(Product.thread_mm == thread_mm)
    if length_mm is not None:
        stmt = stmt.where(Product.length_mm == length_mm)
    if grade is not None:
        stmt = stmt.where(Product.grade == grade.upper())
    stmt = stmt.order_by(Product.sku.asc())
    return list(session.scalars(stmt).all())
