"""Database-backed mock ERP adapter implementing the ErpAdapter contract.

Uses an independent session on the same SQLAlchemy engine so simulated remote writes
persist cleanly even when a `lost_response` failure interrupts the caller's request,
allowing accurate cross-request and cross-restart reconciliation.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.integrations.base import (
    ErpDraftPayload,
    ErpMappingError,
    ErpProductMapping,
    ErpRejectedError,
    ErpRemoteDraft,
    ErpUncertainOutcomeError,
    MockSimulateMode,
)
from app.integrations.models import MockErpRecord

DEFAULT_PARTNER_MAP: dict[str, str] = {
    "cust_atelier_nord": "ERP-PARTNER-NORD",
    "cust_atelier_sud": "ERP-PARTNER-SUD",
}


class MockErpAdapter:
    target_name = "mock_erp"

    def __init__(
        self,
        bind: Engine,
        *,
        partner_map: dict[str, str] | None = None,
        piece_only_skus: set[str] | None = None,
    ) -> None:
        self._session_factory = sessionmaker(
            bind=bind, autoflush=False, autocommit=False, expire_on_commit=False
        )
        self._partner_map = dict(DEFAULT_PARTNER_MAP if partner_map is None else partner_map)
        self._piece_only_skus = set(piece_only_skus or set())

    def _to_remote_draft(self, rec: MockErpRecord) -> ErpRemoteDraft:
        return ErpRemoteDraft(
            remote_id=rec.remote_id,
            idempotency_key=rec.idempotency_key,
            partner_ref=rec.partner_ref,
            external_reference=rec.external_reference,
            currency=rec.currency,
            state=rec.state,
            total_cents=rec.total_cents,
            payload=dict(rec.payload_json),
        )

    def resolve_partner(self, customer_id: str) -> str:
        partner_ref = self._partner_map.get(customer_id)
        if not partner_ref:
            raise ErpMappingError(
                "ERP_PARTNER_UNMAPPED",
                f"Customer '{customer_id}' has no approved ERP partner mapping.",
            )
        return partner_ref

    def resolve_product(
        self, sku: str, pack_qty: int, *, simulate: MockSimulateMode | None = None
    ) -> ErpProductMapping:
        if simulate == "unit_piece_only" or sku in self._piece_only_skus:
            return ErpProductMapping(
                sku=sku,
                remote_product_id=f"ERP-PROD-{sku}",
                uom="piece",
                pack_qty=pack_qty,
            )
        return ErpProductMapping(
            sku=sku,
            remote_product_id=f"ERP-PROD-{sku}",
            uom="box",
            pack_qty=pack_qty,
        )

    def _insert_record(
        self, session: Session, payload: ErpDraftPayload, idempotency_key: str
    ) -> MockErpRecord:
        existing = session.scalar(
            select(MockErpRecord).where(MockErpRecord.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return existing

        canonical = payload.to_canonical_dict()
        rec = MockErpRecord(
            remote_id=f"TMP-{uuid.uuid4().hex[:16]}",
            idempotency_key=idempotency_key,
            partner_ref=payload.partner_ref,
            external_reference=payload.external_reference,
            currency=payload.currency,
            state="draft",
            total_cents=payload.total_cents,
            payload_json=canonical,
        )
        session.add(rec)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            existing = session.scalar(
                select(MockErpRecord).where(MockErpRecord.idempotency_key == idempotency_key)
            )
            if existing is not None:
                return existing
            raise
        rec.remote_id = f"MOCK-SO-{rec.id:05d}"
        session.commit()
        return rec

    def create_draft_quote(
        self,
        payload: ErpDraftPayload,
        *,
        idempotency_key: str,
        simulate: MockSimulateMode | None = None,
    ) -> ErpRemoteDraft:
        mode = simulate or "success"
        if mode == "reject":
            raise ErpRejectedError(
                "MOCK_ERP_REJECTED",
                "Simulated ERP validation rejection (no remote draft created).",
            )
        if mode == "lost_before_write":
            raise ErpUncertainOutcomeError(
                "MOCK_ERP_TIMEOUT_BEFORE_WRITE",
                "Simulated network timeout before remote write; reconcile to confirm.",
            )

        with self._session_factory() as remote_session:
            rec = self._insert_record(remote_session, payload, idempotency_key)
            draft = self._to_remote_draft(rec)

        if mode == "lost_response":
            raise ErpUncertainOutcomeError(
                "MOCK_ERP_RESPONSE_LOST",
                "Simulated lost response after remote draft was written; "
                "reconcile by idempotency key before retrying.",
            )
        return draft

    def get_draft_quote(self, remote_id: str) -> ErpRemoteDraft | None:
        with self._session_factory() as remote_session:
            rec = remote_session.scalar(
                select(MockErpRecord).where(MockErpRecord.remote_id == remote_id)
            )
            return self._to_remote_draft(rec) if rec is not None else None

    def find_by_idempotency_key(self, idempotency_key: str) -> ErpRemoteDraft | None:
        with self._session_factory() as remote_session:
            rec = remote_session.scalar(
                select(MockErpRecord).where(MockErpRecord.idempotency_key == idempotency_key)
            )
            return self._to_remote_draft(rec) if rec is not None else None
