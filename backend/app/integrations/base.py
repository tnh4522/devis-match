"""ERP adapter contract shared by the mock adapter and future Odoo 19 connector."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

ErpUom = Literal["box", "piece"]
MockSimulateMode = Literal[
    "success",
    "reject",
    "lost_response",
    "lost_before_write",
    "unit_piece_only",
]


@dataclass(frozen=True)
class ErpProductMapping:
    sku: str
    remote_product_id: str
    uom: ErpUom
    pack_qty: int


@dataclass(frozen=True)
class ErpDraftLinePayload:
    line_no: int
    sku: str
    remote_product_id: str
    quantity: int  # Boxes — never raw pieces when priced per box.
    uom: ErpUom
    pack_qty: int
    delivered_pieces: int
    unit_price_cents_box: int
    line_total_cents: int
    currency: str


@dataclass(frozen=True)
class ErpDraftPayload:
    quote_id: int
    quote_number: str
    quote_version: int
    customer_id: str
    partner_ref: str
    external_reference: str
    currency: str
    total_boxes: int
    total_pieces: int
    total_cents: int
    lines: tuple[ErpDraftLinePayload, ...]

    def to_canonical_dict(self) -> dict[str, Any]:
        return {
            "currency": self.currency,
            "customer_id": self.customer_id,
            "external_reference": self.external_reference,
            "lines": [
                {
                    "currency": ln.currency,
                    "delivered_pieces": ln.delivered_pieces,
                    "line_no": ln.line_no,
                    "line_total_cents": ln.line_total_cents,
                    "pack_qty": ln.pack_qty,
                    "quantity": ln.quantity,
                    "remote_product_id": ln.remote_product_id,
                    "sku": ln.sku,
                    "unit_price_cents_box": ln.unit_price_cents_box,
                    "uom": ln.uom,
                }
                for ln in self.lines
            ],
            "partner_ref": self.partner_ref,
            "quote_id": self.quote_id,
            "quote_number": self.quote_number,
            "quote_version": self.quote_version,
            "total_boxes": self.total_boxes,
            "total_cents": self.total_cents,
            "total_pieces": self.total_pieces,
        }


@dataclass(frozen=True)
class ErpRemoteDraft:
    remote_id: str
    idempotency_key: str
    partner_ref: str
    external_reference: str
    currency: str
    state: str
    total_cents: int
    payload: dict[str, Any]

    def to_snapshot_dict(self) -> dict[str, Any]:
        return {
            "remote_id": self.remote_id,
            "idempotency_key": self.idempotency_key,
            "partner_ref": self.partner_ref,
            "external_reference": self.external_reference,
            "currency": self.currency,
            "state": self.state,
            "total_cents": self.total_cents,
            "lines": self.payload.get("lines", []),
        }


class ErpMappingError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ErpRejectedError(RuntimeError):
    """Deterministic remote rejection (no remote record was created)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ErpUncertainOutcomeError(RuntimeError):
    """Transport failure or timeout where the remote write may have succeeded."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ErpNotConfiguredError(RuntimeError):
    """Raised when an external ERP target is selected without credentials."""


class ErpAdapter(Protocol):
    target_name: str

    def resolve_partner(self, customer_id: str) -> str: ...

    def resolve_product(
        self, sku: str, pack_qty: int, *, simulate: MockSimulateMode | None = None
    ) -> ErpProductMapping: ...

    def create_draft_quote(
        self,
        payload: ErpDraftPayload,
        *,
        idempotency_key: str,
        simulate: MockSimulateMode | None = None,
    ) -> ErpRemoteDraft: ...

    def get_draft_quote(self, remote_id: str) -> ErpRemoteDraft | None: ...

    def find_by_idempotency_key(self, idempotency_key: str) -> ErpRemoteDraft | None: ...
