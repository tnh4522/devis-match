"""End-to-end rule-based matching engine (Baseline A) for French RFQ lines."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.catalog.models import Product
from app.catalog.repository import (
    filter_products,
    find_alias,
    get_active_catalog_version,
    get_customer_by_id,
)
from app.extraction.rules import extract_line_attributes
from app.extraction.schemas import ExtractionResult, InvalidQuantity
from app.matching.pricing import compute_box_pricing
from app.matching.questions import (
    build_clarify_question,
    build_conflict_question,
    build_pack_review_question,
)
from app.matching.structured import AttributeConflict, Route

BASELINE_A_CONFIG_NAME = "baseline_a"
BASELINE_A_CONFIG_VERSION = "2.0.0"


class InvalidQuantityError(ValueError):
    """Raised when a line states a zero or negative quantity (input validation error)."""

    def __init__(self, line_no: int, errors: list[InvalidQuantity]) -> None:
        self.line_no = line_no
        self.errors = errors
        details = "; ".join(f"{e.source_text!r} ({e.reason})" for e in errors)
        super().__init__(f"Line {line_no}: invalid quantity — {details}")


class CandidateSummary(BaseModel):
    sku: str
    name_fr: str
    head: str
    thread_mm: int
    length_mm: int
    grade: str
    pack_qty: int
    price_cents_box: int
    status: str = "eligible"
    rejection_reasons: list[str] = Field(default_factory=list)


class LineMatchOutput(BaseModel):
    customer: str
    customer_id: str
    catalog_version: str
    line_no: int
    request_fr: str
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
    currency: str = "EUR"
    approval_required: bool = True
    can_export: bool = False
    clarification_question_fr: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    candidates: list[CandidateSummary] = Field(default_factory=list)
    conflicts: list[AttributeConflict] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)


def _to_candidate(
    product: Product, *, status: str = "eligible", rejection_reasons: list[str] | None = None
) -> CandidateSummary:
    return CandidateSummary(
        sku=product.sku,
        name_fr=product.name_fr,
        head=product.head,
        thread_mm=product.thread_mm,
        length_mm=product.length_mm,
        grade=product.grade,
        pack_qty=product.pack_qty,
        price_cents_box=product.price_cents_box,
        status=status,
        rejection_reasons=rejection_reasons or [],
    )


def _missing_fields_for_candidates(
    extraction: ExtractionResult, candidates: list[Product]
) -> list[str]:
    missing: list[str] = []
    checks = (
        ("head", extraction.head, {p.head for p in candidates}),
        ("thread_mm", extraction.thread_mm, {p.thread_mm for p in candidates}),
        ("length_mm", extraction.length_mm, {p.length_mm for p in candidates}),
        ("grade", extraction.grade, {p.grade for p in candidates}),
    )
    for name, extracted_field, distinct_vals in checks:
        if extracted_field is None and len(distinct_vals) > 1:
            missing.append(name)
    return missing


def _reason_for_missing(missing_fields: list[str]) -> str:
    mapping = {
        "grade": "MISSING_GRADE",
        "length_mm": "MISSING_LENGTH",
        "thread_mm": "MISSING_THREAD",
        "head": "MISSING_HEAD",
    }
    if len(missing_fields) == 1:
        return mapping.get(missing_fields[0], "AMBIGUOUS_CANDIDATES")
    return "AMBIGUOUS_CANDIDATES"


def match_text_line(
    session: Session,
    *,
    customer_id: str,
    request_fr: str,
    line_no: int = 1,
    catalog_version_id: int | None = None,
) -> LineMatchOutput:
    """Parse, match, and price a single French RFQ line using Baseline A rules."""
    if catalog_version_id is not None:
        from app.catalog.models import CatalogVersion

        version = session.get(CatalogVersion, catalog_version_id)
    else:
        version = get_active_catalog_version(session)
    if version is None:
        raise LookupError("No active catalog version found; ingest a catalog first.")

    customer = get_customer_by_id(session, customer_id)
    if customer is None:
        raise LookupError(f"Unknown customer_id: {customer_id!r}")

    extraction = extract_line_attributes(request_fr)

    if extraction.invalid_quantities:
        raise InvalidQuantityError(line_no=line_no, errors=extraction.invalid_quantities)

    evidence = extraction.evidence_list()
    requested = extraction.requested.value if extraction.requested is not None else None
    client_ref = extraction.client_ref.value if extraction.client_ref is not None else None

    def _base(route: Route, reason_code: str, **kwargs: Any) -> LineMatchOutput:
        return LineMatchOutput(
            customer=customer.display_name,
            customer_id=customer.id,
            catalog_version=version.version_code,
            line_no=line_no,
            request_fr=request_fr,
            route=route,
            reason_code=reason_code,
            client_ref=client_ref,
            requested=requested,
            evidence=evidence,
            **kwargs,
        )

    # Check internal extraction conflicts first (e.g. "A2 ou A4" or two distinct client refs).
    if extraction.extra_client_refs:
        return _base(
            "CLARIFY",
            "MULTIPLE_CLIENT_REFS",
            clarification_question_fr=build_clarify_question(
                reason_code="MULTIPLE_CLIENT_REFS", missing_fields=[], candidates=[]
            ),
        )

    if any(
        (
            extraction.conflicting_heads,
            extraction.conflicting_threads,
            extraction.conflicting_lengths,
            extraction.conflicting_grades,
        )
    ):
        return _base(
            "CLARIFY",
            "CONFLICTING_ATTRIBUTES",
            clarification_question_fr=build_clarify_question(
                reason_code="CONFLICTING_ATTRIBUTES", missing_fields=[], candidates=[]
            ),
        )

    # Check quantity/unit conflict before quoting.
    if extraction.unit_conflict:
        return _base(
            "CLARIFY",
            "UNIT_CONFLICT",
            clarification_question_fr=build_clarify_question(
                reason_code="UNIT_CONFLICT", missing_fields=[], candidates=[]
            ),
        )

    selected: Product | None = None
    if extraction.client_ref is not None:
        alias_match = find_alias(
            session,
            catalog_version_id=version.id,
            customer_id=customer.id,
            raw_ref=extraction.client_ref.value,
        )
        if alias_match is None:
            return _base("NO_MATCH", "UNKNOWN_CLIENT_REF")

        alias, mapped = alias_match
        evidence = [
            *evidence,
            {
                "field": "alias_resolution",
                "value": mapped.sku,
                "source_text": alias.raw_ref,
                "start": extraction.client_ref.start,
                "end": extraction.client_ref.end,
                "method": "catalog",
                "catalog_version": version.version_code,
                "customer_id": customer.id,
            },
        ]
        conflicts: list[AttributeConflict] = []
        attr_checks = (
            ("head", extraction.head.value if extraction.head else None, mapped.head),
            (
                "thread_mm",
                extraction.thread_mm.value if extraction.thread_mm else None,
                mapped.thread_mm,
            ),
            (
                "length_mm",
                extraction.length_mm.value if extraction.length_mm else None,
                mapped.length_mm,
            ),
            ("grade", extraction.grade.value if extraction.grade else None, mapped.grade),
        )
        for field_name, stated, actual in attr_checks:
            if stated is not None and stated != actual:
                conflicts.append(
                    AttributeConflict(
                        field=field_name,
                        requested=stated,
                        alias_value=actual,
                        alias_sku=mapped.sku,
                    )
                )
        if conflicts:
            reasons = [
                f"{c.field}: expected {c.requested}, alias SKU is {c.alias_value}"
                for c in conflicts
            ]
            return _base(
                "CONFLICT",
                "ALIAS_SPEC_CONFLICT",
                conflicts=conflicts,
                candidates=[_to_candidate(mapped, status="rejected", rejection_reasons=reasons)],
                clarification_question_fr=build_conflict_question(
                    client_ref=client_ref or alias.raw_ref, conflicts=conflicts
                ),
            )
        selected = mapped
    else:
        candidates = filter_products(
            session,
            catalog_version_id=version.id,
            head=extraction.head.value if extraction.head else None,
            thread_mm=extraction.thread_mm.value if extraction.thread_mm else None,
            length_mm=extraction.length_mm.value if extraction.length_mm else None,
            grade=extraction.grade.value if extraction.grade else None,
        )
        if not candidates:
            return _base("NO_MATCH", "NO_CATALOG_MATCH")
        if len(candidates) > 1:
            missing = _missing_fields_for_candidates(extraction, candidates)
            reason = _reason_for_missing(missing)
            return _base(
                "CLARIFY",
                reason,
                missing_fields=missing,
                candidates=[_to_candidate(p) for p in candidates[:5]],
                clarification_question_fr=build_clarify_question(
                    reason_code=reason, missing_fields=missing, candidates=candidates
                ),
            )
        selected = candidates[0]

    # Single SKU identified — verify unit / box-pack clarity and positive quantity.
    if extraction.ambiguous_box_unit:
        return _base(
            "CLARIFY",
            "AMBIGUOUS_BOX_PACK_SIZE",
            candidates=[_to_candidate(selected)],
            clarification_question_fr=build_clarify_question(
                reason_code="AMBIGUOUS_BOX_PACK_SIZE",
                missing_fields=[],
                candidates=[selected],
            ),
        )

    if requested is None:
        return _base(
            "CLARIFY",
            "MISSING_QUANTITY",
            candidates=[_to_candidate(selected)],
            clarification_question_fr=build_clarify_question(
                reason_code="MISSING_QUANTITY", missing_fields=[], candidates=[selected]
            ),
        )

    if (
        extraction.units_per_box is not None
        and extraction.units_per_box.value != selected.pack_qty
    ):
        return _base(
            "CLARIFY",
            "BOX_PACK_MISMATCH",
            candidates=[_to_candidate(selected)],
            clarification_question_fr=build_clarify_question(
                reason_code="BOX_PACK_MISMATCH", missing_fields=[], candidates=[selected]
            ),
        )

    # Check bare box count paired with explicit piece count (e.g. "2 boîtes, 200 pcs" vs pack_qty).
    if (
        extraction.boxes_requested is not None
        and extraction.units_per_box is None
        and extraction.boxes_requested.value * selected.pack_qty != requested
    ):
        return _base(
            "CLARIFY",
            "UNIT_CONFLICT",
            candidates=[_to_candidate(selected)],
            clarification_question_fr=build_clarify_question(
                reason_code="UNIT_CONFLICT", missing_fields=[], candidates=[selected]
            ),
        )

    pricing = compute_box_pricing(
        requested=requested,
        pack_qty=selected.pack_qty,
        price_cents_box=selected.price_cents_box,
    )
    reason_code = (
        "EXACT_BOX_MATCH" if pricing.route == "DRAFT" else "WHOLE_BOX_CONFIRMATION_REQUIRED"
    )
    question = (
        build_pack_review_question(
            pack_qty=pricing.pack_qty,
            boxes=pricing.boxes,
            proposed=pricing.proposed,
            total_cents=pricing.total_cents,
        )
        if pricing.route == "PACK_REVIEW"
        else None
    )
    evidence = [
        *evidence,
        {
            "field": "catalog_pricing",
            "value": {
                "sku": selected.sku,
                "pack_qty": selected.pack_qty,
                "price_cents_box": selected.price_cents_box,
            },
            "source_text": selected.sku,
            "method": "catalog",
            "catalog_version": version.version_code,
        },
    ]

    return LineMatchOutput(
        customer=customer.display_name,
        customer_id=customer.id,
        catalog_version=version.version_code,
        line_no=line_no,
        request_fr=request_fr,
        route=pricing.route,
        reason_code=reason_code,
        client_ref=client_ref,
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
        clarification_question_fr=question,
        evidence=evidence,
        candidates=[_to_candidate(selected)],
    )
