"""Placeholder Odoo 19 External JSON-2 adapter (not enabled until S31 sandbox setup)."""

from __future__ import annotations

from app.integrations.base import (
    ErpDraftPayload,
    ErpNotConfiguredError,
    ErpProductMapping,
    ErpRemoteDraft,
    MockSimulateMode,
)

_UNCONFIGURED_MSG = (
    "Odoo 19 sandbox is not configured. Keep ERP_MODE=mock for offline testing or "
    "configure verified Odoo 19 sandbox credentials before enabling ERP_MODE=odoo."
)


class OdooErpAdapter:
    target_name = "odoo"

    def resolve_partner(self, customer_id: str) -> str:
        raise ErpNotConfiguredError(_UNCONFIGURED_MSG)

    def resolve_product(
        self, sku: str, pack_qty: int, *, simulate: MockSimulateMode | None = None
    ) -> ErpProductMapping:
        raise ErpNotConfiguredError(_UNCONFIGURED_MSG)

    def create_draft_quote(
        self,
        payload: ErpDraftPayload,
        *,
        idempotency_key: str,
        simulate: MockSimulateMode | None = None,
    ) -> ErpRemoteDraft:
        raise ErpNotConfiguredError(_UNCONFIGURED_MSG)

    def get_draft_quote(self, remote_id: str) -> ErpRemoteDraft | None:
        raise ErpNotConfiguredError(_UNCONFIGURED_MSG)

    def find_by_idempotency_key(self, idempotency_key: str) -> ErpRemoteDraft | None:
        raise ErpNotConfiguredError(_UNCONFIGURED_MSG)
