"""Structured (pre-extracted) RFQ line matching and pricing.

Implements the Week 1 decision pipeline on already-parsed attributes (before
Week 2 French NLP/regex extraction). Always queries the database statelessly
scoped to `(active_catalog_version, customer_id)`.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.catalog.models import Product
from app.catalog.repository import (
    filter_products,
    find_alias,
    get_active_catalog_version,
    get_customer_by_id,
)
from app.matching.pricing import compute_box_pricing

Route = Literal["DRAFT", "PACK_REVIEW", "CLARIFY", "CONFLICT", "NO_MATCH"]


class StructuredLineInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    customer_id: str = Field(min_length=1)
    line_no: int = Field(default=1, ge=1)
    requested: int | None = None
    client_ref: str | None = None
    head: str | None = None
    thread_mm: int | None = None
    length_mm: int | None = None
    grade: str | None = None

    @field_validator("requested", "thread_mm", "length_mm")
    @classmethod
    def _validate_positive_optional(cls, value: int | None) -> int | None:
        if value is not None and value <= 0:
            raise ValueError("value must be strictly positive")
        return value

    @field_validator("head", "grade")
    @classmethod
    def _normalize_upper_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned or None

    @field_validator("client_ref")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class AttributeConflict(BaseModel):
    field: str
    requested: Any
    alias_value: Any
    alias_sku: str


class StructuredLineDecision(BaseModel):
    customer: str
    customer_id: str
    catalog_version: str
    line_no: int
    route: Route
    reason_code: str
    client_ref: str | None = None
    sku: str | None = None
    requested: int | None = None
    pack_qty: int | None = None
    boxes: int | None = None
    proposed: int | None = None
    extra: int | None = None
    price_cents_box: int | None = None
    total_cents: int | None = None
    currency: Literal["EUR"] = "EUR"
    approval_required: bool = True
    can_export: bool = False
    conflicts: list[AttributeConflict] = Field(default_factory=list)
    candidate_skus: list[str] = Field(default_factory=list)


def _check_alias_conflicts(item: StructuredLineInput, product: Product) -> list[AttributeConflict]:
    conflicts: list[AttributeConflict] = []
    checks = (
        ("head", item.head, product.head),
        ("thread_mm", item.thread_mm, product.thread_mm),
        ("length_mm", item.length_mm, product.length_mm),
        ("grade", item.grade, product.grade),
    )
    for field_name, stated, actual in checks:
        if stated is not None and stated != actual:
            conflicts.append(
                AttributeConflict(
                    field=field_name,
                    requested=stated,
                    alias_value=actual,
                    alias_sku=product.sku,
                )
            )
    return conflicts


def evaluate_structured_line(
    session: Session,
    item: StructuredLineInput,
) -> StructuredLineDecision:
    """Match a structured line against the active catalog and compute whole-box pricing."""
    version = get_active_catalog_version(session)
    if version is None:
        raise LookupError("No active catalog version found; ingest a catalog first.")

    customer = get_customer_by_id(session, item.customer_id)
    if customer is None:
        raise LookupError(f"Unknown customer_id: {item.customer_id!r}")

    selected: Product | None = None
    if item.client_ref is not None:
        alias_match = find_alias(
            session,
            catalog_version_id=version.id,
            customer_id=customer.id,
            raw_ref=item.client_ref,
        )
        if alias_match is None:
            return StructuredLineDecision(
                customer=customer.display_name,
                customer_id=customer.id,
                catalog_version=version.version_code,
                line_no=item.line_no,
                route="NO_MATCH",
                reason_code="UNKNOWN_CLIENT_REF",
                client_ref=item.client_ref,
                requested=item.requested,
            )

        _alias, mapped_product = alias_match
        conflicts = _check_alias_conflicts(item, mapped_product)
        if conflicts:
            return StructuredLineDecision(
                customer=customer.display_name,
                customer_id=customer.id,
                catalog_version=version.version_code,
                line_no=item.line_no,
                route="CONFLICT",
                reason_code="ALIAS_SPEC_CONFLICT",
                client_ref=item.client_ref,
                requested=item.requested,
                conflicts=conflicts,
            )
        selected = mapped_product
    else:
        candidates = filter_products(
            session,
            catalog_version_id=version.id,
            head=item.head,
            thread_mm=item.thread_mm,
            length_mm=item.length_mm,
            grade=item.grade,
        )
        if not candidates:
            return StructuredLineDecision(
                customer=customer.display_name,
                customer_id=customer.id,
                catalog_version=version.version_code,
                line_no=item.line_no,
                route="NO_MATCH",
                reason_code="NO_CATALOG_MATCH",
                requested=item.requested,
            )
        if len(candidates) > 1:
            return StructuredLineDecision(
                customer=customer.display_name,
                customer_id=customer.id,
                catalog_version=version.version_code,
                line_no=item.line_no,
                route="CLARIFY",
                reason_code="AMBIGUOUS_CANDIDATES",
                requested=item.requested,
                candidate_skus=[p.sku for p in candidates],
            )
        selected = candidates[0]

    if item.requested is None:
        return StructuredLineDecision(
            customer=customer.display_name,
            customer_id=customer.id,
            catalog_version=version.version_code,
            line_no=item.line_no,
            route="CLARIFY",
            reason_code="MISSING_SPEC_OR_QUANTITY",
            client_ref=item.client_ref,
            requested=None,
            candidate_skus=[selected.sku],
        )

    pricing = compute_box_pricing(
        requested=item.requested,
        pack_qty=selected.pack_qty,
        price_cents_box=selected.price_cents_box,
    )
    reason_code = (
        "EXACT_BOX_MATCH" if pricing.route == "DRAFT" else "WHOLE_BOX_CONFIRMATION_REQUIRED"
    )
    return StructuredLineDecision(
        customer=customer.display_name,
        customer_id=customer.id,
        catalog_version=version.version_code,
        line_no=item.line_no,
        route=pricing.route,
        reason_code=reason_code,
        client_ref=item.client_ref,
        sku=selected.sku,
        requested=pricing.requested,
        pack_qty=pricing.pack_qty,
        boxes=pricing.boxes,
        proposed=pricing.proposed,
        extra=pricing.extra,
        price_cents_box=pricing.price_cents_box,
        total_cents=pricing.total_cents,
        currency=pricing.currency,
        approval_required=True,
        can_export=False,
    )
