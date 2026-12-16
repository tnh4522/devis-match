"""Idempotent ERP draft-quote export and read-back reconciliation service."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.catalog.models import utcnow
from app.core.auth import Actor
from app.core.config import Settings, get_settings
from app.intake.service import NotFoundError
from app.integrations.base import (
    ErpAdapter,
    ErpDraftLinePayload,
    ErpDraftPayload,
    ErpMappingError,
    ErpRejectedError,
    ErpRemoteDraft,
    ErpUncertainOutcomeError,
    MockSimulateMode,
)
from app.integrations.mock_adapter import MockErpAdapter
from app.integrations.models import ErpExport
from app.integrations.odoo_adapter import OdooErpAdapter
from app.integrations.schemas import CreateErpExportRequest, ErpExportResponse
from app.quotes.models import Quote
from app.quotes.service import ConflictError, load_exportable_quote


class ErpExportError(RuntimeError):
    """Structured error carrying HTTP status code and the persisted export ledger row."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        code: str,
        export: ErpExportResponse | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.export = export


def _canonical_hash(payload_dict: dict[str, Any]) -> str:
    raw = json.dumps(payload_dict, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _serialize_export(row: ErpExport, *, replayed: bool = False) -> ErpExportResponse:
    return ErpExportResponse(
        id=row.id,
        quote_id=row.quote_id,
        quote_version=row.quote_version,
        target=row.target,  # type: ignore[arg-type]
        idempotency_key=row.idempotency_key,
        payload_hash=row.payload_hash,
        payload=dict(row.payload_json),
        status=row.status,  # type: ignore[arg-type]
        remote_id=row.remote_id,
        remote_state=row.remote_state,
        remote_snapshot=dict(row.remote_snapshot_json) if row.remote_snapshot_json else None,
        reconciled_at=row.reconciled_at,
        error_code=row.error_code,
        error_message=row.error_message,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        replayed=replayed,
    )


def build_erp_adapter(session: Session, settings: Settings | None = None) -> ErpAdapter:
    cfg = settings or get_settings()
    if cfg.erp_mode == "odoo":
        return OdooErpAdapter.from_settings(cfg)
    bind = session.get_bind()
    engine = bind if isinstance(bind, Engine) else bind.engine
    return MockErpAdapter(engine)


def _fallback_payload_dict(quote: Quote, external_ref: str) -> dict[str, Any]:
    return {
        "currency": quote.currency,
        "customer_id": quote.customer_id,
        "external_reference": external_ref,
        "lines": [
            {
                "currency": ln.currency,
                "delivered_pieces": ln.delivered_qty,
                "line_no": ln.line_no,
                "line_total_cents": ln.total_cents,
                "pack_qty": ln.pack_qty,
                "quantity": ln.boxes,
                "sku": ln.sku,
                "unit_price_cents_box": ln.price_cents_box,
                "uom": "box",
            }
            for ln in sorted(quote.lines, key=lambda x: x.line_no)
        ],
        "quote_id": quote.id,
        "quote_number": quote.quote_number,
        "quote_version": quote.version,
        "total_boxes": quote.total_boxes,
        "total_cents": quote.total_cents,
        "total_pieces": quote.total_pieces,
    }


def _build_draft_payload(
    adapter: ErpAdapter,
    quote: Quote,
    *,
    external_reference: str,
    simulate: MockSimulateMode | None = None,
) -> ErpDraftPayload:
    partner_ref = adapter.resolve_partner(quote.customer_id)
    lines: list[ErpDraftLinePayload] = []
    for ln in sorted(quote.lines, key=lambda x: x.line_no):
        mapping = adapter.resolve_product(ln.sku, ln.pack_qty, simulate=simulate)
        if mapping.uom != "box":
            raise ErpMappingError(
                "ERP_UOM_MISMATCH",
                f"ERP product '{mapping.remote_product_id}' uses unit '{mapping.uom}' instead of "
                f"'box' (pack of {ln.pack_qty}). Refusing to send piece quantity against a "
                "per-box price without an approved unit conversion.",
            )
        if mapping.pack_qty != ln.pack_qty:
            raise ErpMappingError(
                "ERP_PACK_QTY_MISMATCH",
                f"ERP pack size ({mapping.pack_qty}) differs from approved quote pack size "
                f"({ln.pack_qty}) for SKU '{ln.sku}'.",
            )
        if ln.boxes * ln.price_cents_box != ln.total_cents:
            raise ErpMappingError(
                "ERP_LINE_TOTAL_MISMATCH",
                f"Quote line {ln.line_no} total does not equal boxes * box price.",
            )
        lines.append(
            ErpDraftLinePayload(
                line_no=ln.line_no,
                sku=ln.sku,
                remote_product_id=mapping.remote_product_id,
                quantity=ln.boxes,
                uom="box",
                pack_qty=ln.pack_qty,
                delivered_pieces=ln.delivered_qty,
                unit_price_cents_box=ln.price_cents_box,
                line_total_cents=ln.total_cents,
                currency=ln.currency,
            )
        )

    return ErpDraftPayload(
        quote_id=quote.id,
        quote_number=quote.quote_number,
        quote_version=quote.version,
        customer_id=quote.customer_id,
        partner_ref=partner_ref,
        external_reference=external_reference,
        currency=quote.currency,
        total_boxes=quote.total_boxes,
        total_pieces=quote.total_pieces,
        total_cents=quote.total_cents,
        lines=tuple(lines),
    )


def _verify_readback(expected: dict[str, Any], remote: ErpRemoteDraft) -> list[str]:
    mismatches: list[str] = []
    if remote.state != "draft":
        mismatches.append(f"state expected 'draft', got {remote.state!r}")
    if remote.partner_ref != expected["partner_ref"]:
        mismatches.append(
            f"partner_ref expected {expected['partner_ref']!r}, got {remote.partner_ref!r}"
        )
    if remote.currency != expected["currency"]:
        mismatches.append(f"currency expected {expected['currency']!r}, got {remote.currency!r}")
    if remote.total_cents != expected["total_cents"]:
        mismatches.append(
            f"total_cents expected {expected['total_cents']}, got {remote.total_cents}"
        )

    exp_lines = expected.get("lines", [])
    rem_lines = remote.payload.get("lines", [])
    if len(rem_lines) != len(exp_lines):
        mismatches.append(f"line count expected {len(exp_lines)}, got {len(rem_lines)}")
        return mismatches

    for exp_ln, rem_ln in zip(exp_lines, rem_lines, strict=True):
        for field in (
            "line_no",
            "remote_product_id",
            "uom",
            "quantity",
            "unit_price_cents_box",
            "line_total_cents",
        ):
            if rem_ln.get(field) != exp_ln.get(field):
                mismatches.append(
                    f"line {exp_ln['line_no']} {field} expected "
                    f"{exp_ln.get(field)!r}, got {rem_ln.get(field)!r}"
                )
        if rem_ln.get("uom") != "box":
            mismatches.append(f"line {exp_ln['line_no']} uom must be 'box'")
    return mismatches


def _resolve_existing_key(existing: ErpExport, payload_hash: str) -> ErpExportResponse:
    serialized = _serialize_export(existing, replayed=True)
    if existing.payload_hash != payload_hash:
        raise ConflictError(
            f"Idempotency key '{existing.idempotency_key}' was already used with a different "
            "payload.",
            code="IDEMPOTENCY_PAYLOAD_MISMATCH",
            details={
                "existing_export_id": existing.id,
                "existing_status": existing.status,
                "existing_payload_hash": existing.payload_hash,
                "requested_payload_hash": payload_hash,
            },
        )
    if existing.status == "SUCCEEDED":
        return serialized
    if existing.status == "PENDING":
        raise ConflictError(
            "An ERP export with this idempotency key is currently in progress.",
            code="ERP_EXPORT_IN_PROGRESS",
            details={"export": serialized.model_dump(mode="json")},
        )
    if existing.status == "UNKNOWN":
        raise ConflictError(
            "The previous ERP export with this key ended in UNKNOWN state; "
            "reconcile it before initiating another write.",
            code="ERP_EXPORT_RECONCILE_REQUIRED",
            details={"export": serialized.model_dump(mode="json")},
        )
    raise ConflictError(
        "The previous ERP export with this idempotency key failed; "
        "use a new idempotency key to retry.",
        code="ERP_EXPORT_KEY_FAILED",
        details={"export": serialized.model_dump(mode="json")},
    )


def create_erp_export(
    session: Session,
    quote_id: int,
    payload: CreateErpExportRequest,
    actor: Actor,
    *,
    settings: Settings | None = None,
    adapter: ErpAdapter | None = None,
) -> ErpExportResponse:
    """Create an idempotent ERP draft quote export for an approved, non-drifted quote."""
    cfg = settings or get_settings()
    if payload.simulate is not None and cfg.erp_mode != "mock":
        raise ValueError("The 'simulate' option is only allowed when ERP_MODE=mock.")

    quote = load_exportable_quote(session, quote_id)
    erp = adapter or build_erp_adapter(session, cfg)
    target = erp.target_name
    idempotency_key = payload.idempotency_key or f"quote-{quote.quote_number}"
    external_ref = payload.external_reference or quote.quote_number
    simulate = payload.simulate if cfg.erp_mode == "mock" else None

    try:
        draft_payload = _build_draft_payload(
            erp, quote, external_reference=external_ref, simulate=simulate
        )
    except ErpMappingError as exc:
        fallback = _fallback_payload_dict(quote, external_ref)
        fallback_hash = _canonical_hash(fallback)
        existing_key = session.scalar(
            select(ErpExport).where(
                ErpExport.target == target,
                ErpExport.idempotency_key == idempotency_key,
            )
        )
        if existing_key is not None:
            return _resolve_existing_key(existing_key, fallback_hash)

        failed = ErpExport(
            quote_id=quote.id,
            quote_version=quote.version,
            target=target,
            idempotency_key=idempotency_key,
            payload_hash=fallback_hash,
            payload_json=fallback,
            status="FAILED",
            error_code=exc.code,
            error_message=str(exc),
            created_by=actor.id,
        )
        session.add(failed)
        session.commit()
        session.refresh(failed)
        raise ErpExportError(
            str(exc), status_code=422, code=exc.code, export=_serialize_export(failed)
        ) from exc

    canonical = draft_payload.to_canonical_dict()
    payload_hash = _canonical_hash(canonical)

    existing_key = session.scalar(
        select(ErpExport).where(
            ErpExport.target == target,
            ErpExport.idempotency_key == idempotency_key,
        )
    )
    if existing_key is not None:
        return _resolve_existing_key(existing_key, payload_hash)

    existing_active = session.scalar(
        select(ErpExport).where(
            ErpExport.target == target,
            ErpExport.quote_id == quote.id,
            ErpExport.status.in_(("PENDING", "SUCCEEDED", "UNKNOWN")),
        )
    )
    if existing_active is not None:
        serialized_active = _serialize_export(existing_active, replayed=True)
        code = (
            "QUOTE_ALREADY_EXPORTED"
            if existing_active.status == "SUCCEEDED"
            else (
                "ERP_EXPORT_RECONCILE_REQUIRED"
                if existing_active.status == "UNKNOWN"
                else "ERP_EXPORT_IN_PROGRESS"
            )
        )
        raise ConflictError(
            f"Quote {quote.quote_number} already has an active ERP export "
            f"(key '{existing_active.idempotency_key}', status {existing_active.status}).",
            code=code,
            details={"export": serialized_active.model_dump(mode="json")},
        )

    record = ErpExport(
        quote_id=quote.id,
        quote_version=quote.version,
        target=target,
        idempotency_key=idempotency_key,
        payload_hash=payload_hash,
        payload_json=canonical,
        status="PENDING",
        created_by=actor.id,
    )
    session.add(record)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        existing_race = session.scalar(
            select(ErpExport).where(
                ErpExport.target == target,
                ErpExport.idempotency_key == idempotency_key,
            )
        )
        if existing_race is not None:
            return _resolve_existing_key(existing_race, payload_hash)
        raise ConflictError(
            "A concurrent ERP export is already active for this quote.",
            code="ERP_EXPORT_IN_PROGRESS",
        ) from None
    session.refresh(record)

    try:
        remote = erp.create_draft_quote(
            draft_payload, idempotency_key=idempotency_key, simulate=simulate
        )
    except ErpRejectedError as exc:
        record.status = "FAILED"
        record.error_code = exc.code
        record.error_message = str(exc)
        record.updated_at = utcnow()
        session.commit()
        session.refresh(record)
        raise ErpExportError(
            str(exc), status_code=502, code=exc.code, export=_serialize_export(record)
        ) from exc
    except ErpUncertainOutcomeError as exc:
        record.status = "UNKNOWN"
        record.error_code = exc.code
        record.error_message = str(exc)
        record.updated_at = utcnow()
        session.commit()
        session.refresh(record)
        raise ErpExportError(
            str(exc), status_code=504, code=exc.code, export=_serialize_export(record)
        ) from exc
    except Exception as exc:  # noqa: BLE001 — unexpected transport failure -> UNKNOWN
        record.status = "UNKNOWN"
        record.error_code = "ERP_UNEXPECTED_ERROR"
        record.error_message = str(exc)
        record.updated_at = utcnow()
        session.commit()
        session.refresh(record)
        raise ErpExportError(
            f"Unexpected ERP transport error; reconcile before retrying: {exc}",
            status_code=504,
            code="ERP_UNEXPECTED_ERROR",
            export=_serialize_export(record),
        ) from exc

    # Read back from remote and verify every key commercial field before marking SUCCEEDED.
    fetched = erp.get_draft_quote(remote.remote_id)
    if fetched is None:
        record.status = "UNKNOWN"
        record.remote_id = remote.remote_id
        record.error_code = "ERP_READBACK_MISSING"
        record.error_message = (
            f"Remote returned id '{remote.remote_id}' but read-back returned null; reconcile."
        )
        record.updated_at = utcnow()
        session.commit()
        session.refresh(record)
        raise ErpExportError(
            record.error_message,
            status_code=504,
            code="ERP_READBACK_MISSING",
            export=_serialize_export(record),
        )

    mismatches = _verify_readback(canonical, fetched)
    if mismatches:
        record.status = "FAILED"
        record.remote_id = fetched.remote_id
        record.remote_state = fetched.state
        record.remote_snapshot_json = fetched.to_snapshot_dict()
        record.error_code = "ERP_READBACK_MISMATCH"
        record.error_message = "; ".join(mismatches)
        record.updated_at = utcnow()
        session.commit()
        session.refresh(record)
        raise ErpExportError(
            f"ERP read-back mismatch: {record.error_message}",
            status_code=502,
            code="ERP_READBACK_MISMATCH",
            export=_serialize_export(record),
        )

    now = utcnow()
    record.status = "SUCCEEDED"
    record.remote_id = fetched.remote_id
    record.remote_state = fetched.state
    record.remote_snapshot_json = fetched.to_snapshot_dict()
    record.reconciled_at = now
    record.error_code = None
    record.error_message = None
    record.updated_at = now
    session.commit()
    session.refresh(record)
    return _serialize_export(record, replayed=False)


def reconcile_erp_export(
    session: Session,
    export_id: int,
    *,
    settings: Settings | None = None,
    adapter: ErpAdapter | None = None,
) -> ErpExportResponse:
    """Reconcile an UNKNOWN ERP export by querying the remote store via idempotency key."""
    record = session.get(ErpExport, export_id)
    if record is None:
        raise NotFoundError(f"ERP export {export_id} not found.")
    if record.status == "SUCCEEDED":
        return _serialize_export(record, replayed=True)
    if record.status != "UNKNOWN":
        raise ConflictError(
            f"Only UNKNOWN ERP exports can be reconciled (current status: {record.status}).",
            code="INVALID_EXPORT_STATUS",
        )

    cfg = settings or get_settings()
    erp = adapter or build_erp_adapter(session, cfg)
    remote = erp.find_by_idempotency_key(record.idempotency_key)
    now = utcnow()
    if remote is None:
        record.status = "FAILED"
        record.error_code = "REMOTE_NOT_FOUND_ON_RECONCILE"
        record.error_message = (
            "No remote draft matched this idempotency key during reconciliation. "
            "Safe to retry with a new idempotency key."
        )
        record.reconciled_at = now
        record.updated_at = now
        session.commit()
        session.refresh(record)
        return _serialize_export(record, replayed=False)

    mismatches = _verify_readback(dict(record.payload_json), remote)
    if mismatches:
        record.status = "FAILED"
        record.remote_id = remote.remote_id
        record.remote_state = remote.state
        record.remote_snapshot_json = remote.to_snapshot_dict()
        record.error_code = "ERP_READBACK_MISMATCH"
        record.error_message = "; ".join(mismatches)
        record.reconciled_at = now
        record.updated_at = now
        session.commit()
        session.refresh(record)
        raise ErpExportError(
            f"ERP reconciliation mismatch: {record.error_message}",
            status_code=409,
            code="ERP_READBACK_MISMATCH",
            export=_serialize_export(record),
        )

    record.status = "SUCCEEDED"
    record.remote_id = remote.remote_id
    record.remote_state = remote.state
    record.remote_snapshot_json = remote.to_snapshot_dict()
    record.reconciled_at = now
    record.error_code = None
    record.error_message = None
    record.updated_at = now
    session.commit()
    session.refresh(record)
    return _serialize_export(record, replayed=False)


def list_quote_erp_exports(session: Session, quote_id: int) -> list[ErpExportResponse]:
    exists = session.scalar(select(Quote.id).where(Quote.id == quote_id))
    if exists is None:
        raise NotFoundError(f"Quote {quote_id} not found.")
    rows = session.scalars(
        select(ErpExport).where(ErpExport.quote_id == quote_id).order_by(ErpExport.id.desc())
    ).all()
    return [_serialize_export(row, replayed=False) for row in rows]
