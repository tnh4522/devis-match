"""End-to-end matching engine supporting Config A (rules), B (+RapidFuzz), and C (+AI)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.models import CatalogVersion, Product
from app.catalog.repository import (
    filter_products,
    find_alias,
    get_active_catalog_version,
    get_customer_by_id,
)
from app.core.config import MatchConfigName
from app.extraction.ai_extractor import AIExtractor
from app.extraction.ai_schemas import PROMPT_VERSION
from app.extraction.ai_verifier import merge_verified_ai_extraction, should_invoke_ai
from app.extraction.local_runtime import LineExtractor, RegexLineExtractor
from app.extraction.rules import extract_line_attributes
from app.extraction.schemas import ExtractedField, ExtractionResult, InvalidQuantity
from app.matching.pricing import compute_box_pricing
from app.matching.questions import (
    build_clarify_question,
    build_conflict_question,
    build_pack_review_question,
)
from app.matching.ranking import (
    ScorerFn,
    explain_rejected_near_matches,
    rank_eligible_candidates,
)
from app.matching.structured import AttributeConflict, Route

BASELINE_A_CONFIG_NAME = "baseline_a"
BASELINE_A_CONFIG_VERSION = "2.0.0"

V2_AI_FIRST_CONFIGS: frozenset[str] = frozenset(
    {
        "baseline_regex",
        "ai_crf",
        "ai_bilstm_crf",
        "ai_camembert",
        "ai_camembert_calibrated",
    }
)

CONFIG_VERSIONS: dict[MatchConfigName, str] = {
    "baseline_regex": "2.0.0",
    "ai_crf": "2.0.0",
    "ai_bilstm_crf": "2.0.0",
    "ai_camembert": "2.0.0",
    "ai_camembert_calibrated": "2.0.0",
    "baseline_a": "2.0.0",
    "config_b": "3.0.0",
    "config_c": "3.0.0",
}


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
    score: float | None = None
    score_source: str = "rule_filter"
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
    rejected_candidates: list[CandidateSummary] = Field(default_factory=list)
    conflicts: list[AttributeConflict] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    ai_suggestions: list[dict[str, Any]] = Field(default_factory=list)
    ai_trace: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None


def _to_candidate(
    product: Product,
    *,
    status: str = "eligible",
    score: float | None = None,
    score_source: str = "rule_filter",
    rejection_reasons: list[str] | None = None,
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
        score=score,
        score_source=score_source,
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


def _apply_manual_overrides(
    extraction: ExtractionResult,
    overrides: dict[str, Any],
) -> ExtractionResult:
    """Apply explicit reviewer overrides while keeping original_text untouched."""
    updated = extraction.model_copy(deep=True)
    for key in ("client_ref", "head", "thread_mm", "length_mm", "grade", "requested"):
        if key not in overrides:
            continue
        val = overrides[key]
        if val is None or (isinstance(val, str) and not val.strip()):
            setattr(updated, key, None)
            if key == "client_ref":
                updated.extra_client_refs = []
            elif key == "head":
                updated.conflicting_heads = []
            elif key == "thread_mm":
                updated.conflicting_threads = []
            elif key == "length_mm":
                updated.conflicting_lengths = []
            elif key == "grade":
                updated.conflicting_grades = []
            continue

        if key in {"client_ref", "head", "grade"}:
            clean_val: Any = str(val).strip().upper()
        else:
            if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
                raise ValueError(f"Override '{key}' must be a strictly positive integer.")
            clean_val = val

        field = ExtractedField(
            value=clean_val,
            source_text=f"override:{clean_val}",
            start=0,
            end=0,
            method="manual_override",
        )
        setattr(updated, key, field)
        if key == "client_ref":
            updated.extra_client_refs = []
        elif key == "head":
            updated.conflicting_heads = []
        elif key == "thread_mm":
            updated.conflicting_threads = []
        elif key == "length_mm":
            updated.conflicting_lengths = []
        elif key == "grade":
            updated.conflicting_grades = []
        elif key == "requested":
            updated.invalid_quantities = []
            updated.unit_conflict = False
            updated.unit_conflict_detail = None
            updated.ambiguous_box_unit = False
            updated.boxes_requested = None
            updated.units_per_box = None
    return updated


def match_text_line(
    session: Session,
    *,
    customer_id: str,
    request_fr: str,
    line_no: int = 1,
    catalog_version_id: int | None = None,
    config_name: MatchConfigName = "baseline_a",
    ai_extractor: AIExtractor | None = None,
    line_extractor: LineExtractor | None = None,
    rank_scorer: ScorerFn | None = None,
    rank_score_source: str = "rapidfuzz",
    overrides: dict[str, Any] | None = None,
    forced_sku: str | None = None,
) -> LineMatchOutput:
    """Parse, match, optionally rank, and price a single French RFQ line."""
    if catalog_version_id is not None:
        version = session.get(CatalogVersion, catalog_version_id)
    else:
        version = get_active_catalog_version(session)
    if version is None:
        raise LookupError("No active catalog version found; ingest a catalog first.")

    customer = get_customer_by_id(session, customer_id)
    if customer is None:
        raise LookupError(f"Unknown customer_id: {customer_id!r}")

    ai_suggestions: list[dict[str, Any]] = []
    ai_trace: dict[str, Any] | None = None
    ai_error_code: str | None = None
    ai_error_message: str | None = None

    if config_name in V2_AI_FIRST_CONFIGS:
        # AI-first v2.0 extraction (runs directly, never silently backed by regex).
        active_ext = line_extractor
        if active_ext is None and config_name == "baseline_regex":
            active_ext = RegexLineExtractor()
        if active_ext is None:
            return LineMatchOutput(
                customer=customer.display_name,
                customer_id=customer.id,
                catalog_version=version.version_code,
                line_no=line_no,
                request_fr=request_fr,
                route="CLARIFY",
                reason_code="MODEL_NOT_LOADED",
                clarification_question_fr=(
                    "Le modèle d'extraction local n'est pas chargé. Vérification manuelle requise."
                ),
                ai_trace={
                    "status": "disabled",
                    "model": config_name,
                    "is_real_call": False,
                    "error_code": "MODEL_NOT_LOADED",
                },
                error_code="MODEL_NOT_LOADED",
                error_message=f"Model bundle for config {config_name!r} is not loaded.",
            )
        ext_out = active_ext.extract(request_fr)
        extraction = ext_out.extraction
        ai_suggestions = list(ext_out.suggestions)
        ai_trace = dict(ext_out.trace)
    else:
        extraction = extract_line_attributes(request_fr)

    if overrides:
        extraction = _apply_manual_overrides(extraction, overrides)

    if extraction.invalid_quantities:
        raise InvalidQuantityError(line_no=line_no, errors=extraction.invalid_quantities)

    # Manual SKU selection (never alters shared customer_aliases).
    if forced_sku is not None and forced_sku.strip():
        sku_clean = forced_sku.strip()
        forced_product = session.scalar(
            select(Product).where(
                Product.catalog_version_id == version.id,
                Product.sku == sku_clean,
            )
        )
        if forced_product is None:
            raise ValueError(
                f"SKU {sku_clean!r} does not exist in catalog version {version.version_code!r}."
            )
        evidence = [
            *extraction.evidence_list(),
            {
                "field": "forced_sku",
                "value": forced_product.sku,
                "source_text": f"manual_sku:{forced_product.sku}",
                "method": "manual_override",
                "catalog_version": version.version_code,
            },
        ]
        requested_val = extraction.requested.value if extraction.requested is not None else None
        if requested_val is None:
            return LineMatchOutput(
                customer=customer.display_name,
                customer_id=customer.id,
                catalog_version=version.version_code,
                line_no=line_no,
                request_fr=request_fr,
                route="CLARIFY",
                reason_code="MISSING_QUANTITY",
                client_ref=extraction.client_ref.value if extraction.client_ref else None,
                requested=None,
                evidence=evidence,
                candidates=[_to_candidate(forced_product, score_source="manual_override")],
                clarification_question_fr=build_clarify_question(
                    reason_code="MISSING_QUANTITY",
                    missing_fields=[],
                    candidates=[forced_product],
                ),
            )
        pricing = compute_box_pricing(
            requested=requested_val,
            pack_qty=forced_product.pack_qty,
            price_cents_box=forced_product.price_cents_box,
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
        evidence.append(
            {
                "field": "catalog_pricing",
                "value": {
                    "sku": forced_product.sku,
                    "pack_qty": forced_product.pack_qty,
                    "price_cents_box": forced_product.price_cents_box,
                },
                "source_text": forced_product.sku,
                "method": "catalog",
                "catalog_version": version.version_code,
            }
        )
        return LineMatchOutput(
            customer=customer.display_name,
            customer_id=customer.id,
            catalog_version=version.version_code,
            line_no=line_no,
            request_fr=request_fr,
            route=pricing.route,
            reason_code=reason_code,
            client_ref=extraction.client_ref.value if extraction.client_ref else None,
            sku=forced_product.sku,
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
            candidates=[_to_candidate(forced_product, score_source="manual_override")],
        )

    if config_name == "config_c":
        invoke, gate_reason = should_invoke_ai(extraction)
        if not invoke:
            ai_trace = {
                "status": "skipped",
                "gate_triggered": False,
                "gate_reason": gate_reason,
                "unparsed_tokens": extraction.unparsed_tokens,
                "prompt_version": PROMPT_VERSION,
                "is_real_call": False,
                "verified_fields": [],
            }
        elif ai_extractor is None:
            ai_trace = {
                "status": "disabled",
                "gate_triggered": True,
                "gate_reason": gate_reason,
                "unparsed_tokens": extraction.unparsed_tokens,
                "prompt_version": PROMPT_VERSION,
                "is_real_call": False,
                "verified_fields": [],
            }
        else:
            call_res = ai_extractor.extract(request_fr)
            verified_fields: list[str] = []
            if call_res.status == "ok" and call_res.payload is not None:
                extraction, raw_suggestions, verified_fields = merge_verified_ai_extraction(
                    extraction, call_res.payload
                )
                ai_suggestions = [s.model_dump() for s in raw_suggestions]
            elif call_res.status not in {"disabled", "skipped"}:
                ai_error_code = call_res.error_code or call_res.status.upper()
                ai_error_message = call_res.error_message

            ai_trace = {
                "status": call_res.status,
                "gate_triggered": True,
                "gate_reason": gate_reason,
                "unparsed_tokens": extraction.unparsed_tokens,
                "model": call_res.model,
                "prompt_version": call_res.prompt_version,
                "is_real_call": call_res.is_real_call,
                "latency_ms": call_res.latency_ms,
                "input_tokens": call_res.input_tokens,
                "output_tokens": call_res.output_tokens,
                "thought_tokens": call_res.thought_tokens,
                "total_tokens": call_res.total_tokens,
                "estimated_cost_usd": call_res.estimated_cost_usd,
                "error_code": call_res.error_code,
                "error_message": call_res.error_message,
                "verified_fields": verified_fields,
            }

    evidence = extraction.evidence_list()
    requested = extraction.requested.value if extraction.requested is not None else None
    client_ref = extraction.client_ref.value if extraction.client_ref is not None else None
    use_ranking = config_name in {"config_b", "config_c"} or config_name in V2_AI_FIRST_CONFIGS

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
            ai_suggestions=ai_suggestions,
            ai_trace=ai_trace,
            error_code=ai_error_code,
            error_message=ai_error_message,
            **kwargs,
        )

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
            rejected = _to_candidate(mapped, status="rejected", rejection_reasons=reasons)
            return _base(
                "CONFLICT",
                "ALIAS_SPEC_CONFLICT",
                conflicts=conflicts,
                candidates=[rejected],
                rejected_candidates=[rejected],
                clarification_question_fr=build_conflict_question(
                    client_ref=client_ref or alias.raw_ref, conflicts=conflicts
                ),
            )
        selected = mapped
    else:
        head_v = extraction.head.value if extraction.head else None
        thread_v = extraction.thread_mm.value if extraction.thread_mm else None
        length_v = extraction.length_mm.value if extraction.length_mm else None
        grade_v = extraction.grade.value if extraction.grade else None

        eligible = filter_products(
            session,
            catalog_version_id=version.id,
            head=head_v,
            thread_mm=thread_v,
            length_mm=length_v,
            grade=grade_v,
        )
        if not eligible:
            all_products = filter_products(session, catalog_version_id=version.id)
            near_rejected = explain_rejected_near_matches(
                all_products,
                head=head_v,
                thread_mm=thread_v,
                length_mm=length_v,
                grade=grade_v,
                limit=3,
            )
            return _base(
                "NO_MATCH",
                "NO_CATALOG_MATCH",
                rejected_candidates=[
                    _to_candidate(p, status="rejected", rejection_reasons=reasons)
                    for p, reasons in near_rejected
                ],
            )
        if len(eligible) > 1:
            missing = _missing_fields_for_candidates(extraction, eligible)
            reason = _reason_for_missing(missing)
            if use_ranking:
                ranked = rank_eligible_candidates(
                    request_fr, eligible, limit=5, scorer=rank_scorer
                )
                cand_summaries = [
                    _to_candidate(p, score=sc, score_source=rank_score_source) for p, sc in ranked
                ]
            else:
                cand_summaries = [_to_candidate(p) for p in eligible[:5]]
            return _base(
                "CLARIFY",
                reason,
                missing_fields=missing,
                candidates=cand_summaries,
                clarification_question_fr=build_clarify_question(
                    reason_code=reason, missing_fields=missing, candidates=eligible
                ),
            )
        selected = eligible[0]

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

    selected_summary = (
        _to_candidate(
            selected,
            score=rank_eligible_candidates(request_fr, [selected], limit=1, scorer=rank_scorer)[0][
                1
            ],
            score_source="rapidfuzz",
        )
        if use_ranking and extraction.client_ref is None
        else _to_candidate(selected)
    )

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
        candidates=[selected_summary],
        ai_suggestions=ai_suggestions,
        ai_trace=ai_trace,
        error_code=ai_error_code,
        error_message=ai_error_message,
    )
