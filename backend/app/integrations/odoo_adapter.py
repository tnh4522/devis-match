"""Odoo 19 External JSON-2 API adapter (`POST /json/2/<model>/<method>`).

Authenticates with a user-scoped Bearer API key (`Authorization: bearer <key>`)
and `X-Odoo-Database` header against an Odoo 19 instance with `sale_management`
installed. Field names (`product_uom_id`, `tax_ids`, `uom.uom.factor`) are verified
against Odoo 19 (`19.0-20261215`).

Safety and idempotency guarantees:
- Creates **draft quotations only** (`state = "draft"`). Never confirms orders
  or triggers customer emails.
- Sends header + inline `order_line` commands (`[0, 0, vals]`) in a single
  `sale.order/create` request so header and lines commit in one Odoo transaction.
- Inspects each product's `uom.uom` (`factor` and `name`) and returns `uom="piece"`
  when not configured as a box/pack unit so the caller blocks export before sending
  piece quantities against a per-box price (`ERP_UOM_MISMATCH`).
- Stores `idempotency_key` in `sale.order.client_order_ref` for lookup during
  reconciliation. Standard Odoo 19 does **not** enforce a database-level `UNIQUE`
  constraint on `client_order_ref` without a custom server module; duplicate
  prevention across retries is enforced by DevisMatch's local `erp_exports`
  unique constraints plus `POST /erp-exports/{id}/reconcile`, not by an Odoo-side
  unique index.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx

from app.core.config import Settings
from app.integrations.base import (
    ErpDraftPayload,
    ErpMappingError,
    ErpNotConfiguredError,
    ErpProductMapping,
    ErpRejectedError,
    ErpRemoteDraft,
    ErpUncertainOutcomeError,
    ErpUom,
    MockSimulateMode,
)
from app.integrations.mock_adapter import DEFAULT_PARTNER_MAP

_BOX_UOM_PREFIXES = ("box", "boite", "boîte", "pack", "carton")


def _eur_to_cents(value: Any) -> int:
    dec = Decimal(str(value))
    return int((dec * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _cents_to_eur_float(cents: int) -> float:
    return float((Decimal(cents) / Decimal(100)).quantize(Decimal("0.01")))


def _classify_uom(name: str, factor: float) -> tuple[ErpUom, int]:
    cleaned = name.strip().lower()
    rounded = round(factor)
    is_whole_pack = rounded >= 2 and abs(factor - rounded) < 1e-4
    if is_whole_pack and cleaned.startswith(_BOX_UOM_PREFIXES):
        return "box", int(rounded)
    return "piece", max(1, int(rounded)) if abs(factor - rounded) < 1e-4 else 1


class OdooErpAdapter:
    target_name = "odoo"

    def __init__(
        self,
        *,
        base_url: str,
        database: str,
        api_key: str,
        timeout_seconds: float = 10.0,
        partner_map: dict[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self._database = database.strip()
        self._api_key = api_key.strip()
        self._timeout = float(timeout_seconds)
        self._partner_map = dict(DEFAULT_PARTNER_MAP if partner_map is None else partner_map)
        self._transport = transport
        # Short-lived caches scoped to one adapter instance (per-request / per-call).
        self._partner_ids: dict[str, int] = {}
        self._product_ids: dict[str, int] = {}
        self._product_uom_ids: dict[str, int] = {}
        self._uom_cache: dict[int, tuple[ErpUom, int, str]] = {}

    @classmethod
    def from_settings(cls, settings: Settings) -> OdooErpAdapter:
        url = settings.odoo_url.strip()
        db = settings.odoo_db.strip()
        key = settings.odoo_api_key.get_secret_value().strip()
        if not url or not db or not key:
            raise ErpNotConfiguredError(
                "Odoo 19 External JSON-2 API is not configured. Set ODOO_URL, ODOO_DB, and "
                "ODOO_API_KEY (or keep ERP_MODE=mock for offline operation)."
            )
        return cls(
            base_url=url,
            database=db,
            api_key=key,
            timeout_seconds=settings.odoo_timeout_seconds,
        )

    def _call(self, model: str, method: str, params: dict[str, Any]) -> Any:
        url = f"{self._base_url}/json/2/{model}/{method}"
        headers = {
            "Authorization": f"bearer {self._api_key}",
            "Content-Type": "application/json; charset=utf-8",
            "X-Odoo-Database": self._database,
            "Accept": "application/json",
        }
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                resp = client.post(url, headers=headers, json=params)
        except httpx.TimeoutException as exc:
            raise ErpUncertainOutcomeError(
                "ODOO_TIMEOUT",
                f"Odoo request {model}/{method} timed out after {self._timeout}s; "
                "reconcile before retrying.",
            ) from exc
        except httpx.TransportError as exc:
            raise ErpUncertainOutcomeError(
                "ODOO_TRANSPORT_ERROR",
                f"Odoo transport error on {model}/{method}: {exc}",
            ) from exc

        if 400 <= resp.status_code < 500:
            detail = resp.text[:400]
            try:
                body = resp.json()
                if isinstance(body, dict) and body.get("message"):
                    detail = str(body["message"])
            except Exception:  # noqa: BLE001
                pass
            raise ErpRejectedError(
                f"ODOO_HTTP_{resp.status_code}",
                f"Odoo rejected {model}/{method} (HTTP {resp.status_code}): {detail}",
            )
        if resp.status_code >= 500:
            raise ErpUncertainOutcomeError(
                f"ODOO_HTTP_{resp.status_code}",
                f"Odoo server error on {model}/{method} (HTTP {resp.status_code}); "
                "reconcile before retrying.",
            )
        return resp.json()

    def _lookup_uom(self, uom_id: int) -> tuple[ErpUom, int, str]:
        if uom_id in self._uom_cache:
            return self._uom_cache[uom_id]
        rows = self._call(
            "uom.uom",
            "search_read",
            {"domain": [["id", "=", uom_id]], "fields": ["id", "name", "factor"], "limit": 1},
        )
        if not rows:
            raise ErpMappingError("ODOO_UOM_NOT_FOUND", f"Odoo UoM id {uom_id} was not found.")
        row = rows[0]
        name = str(row["name"])
        factor = float(row.get("factor", 1.0))
        kind, pack_qty = _classify_uom(name, factor)
        info = (kind, pack_qty, name)
        self._uom_cache[uom_id] = info
        return info

    def _lookup_currency_id(self, code: str) -> int:
        rows = self._call(
            "res.currency",
            "search_read",
            {"domain": [["name", "=", code]], "fields": ["id", "name"], "limit": 1},
        )
        if not rows:
            raise ErpMappingError(
                "ODOO_CURRENCY_NOT_FOUND", f"Currency '{code}' is not active in Odoo."
            )
        return int(rows[0]["id"])

    def resolve_partner(self, customer_id: str) -> str:
        partner_ref = self._partner_map.get(customer_id)
        if not partner_ref:
            raise ErpMappingError(
                "ERP_PARTNER_UNMAPPED",
                f"Customer '{customer_id}' has no approved Odoo partner reference mapping.",
            )
        rows = self._call(
            "res.partner",
            "search_read",
            {"domain": [["ref", "=", partner_ref]], "fields": ["id", "name", "ref"], "limit": 2},
        )
        if not rows:
            raise ErpMappingError(
                "ODOO_PARTNER_NOT_FOUND",
                f"No Odoo partner found with ref '{partner_ref}' for customer '{customer_id}'.",
            )
        if len(rows) > 1:
            raise ErpMappingError(
                "ODOO_PARTNER_AMBIGUOUS",
                f"Multiple Odoo partners share ref '{partner_ref}'.",
            )
        self._partner_ids[partner_ref] = int(rows[0]["id"])
        return partner_ref

    def resolve_product(
        self, sku: str, pack_qty: int, *, simulate: MockSimulateMode | None = None
    ) -> ErpProductMapping:
        _ = (pack_qty, simulate)
        rows = self._call(
            "product.product",
            "search_read",
            {
                "domain": [["default_code", "=", sku]],
                "fields": ["id", "default_code", "name", "uom_id"],
                "limit": 2,
            },
        )
        if not rows:
            raise ErpMappingError(
                "ODOO_PRODUCT_NOT_FOUND",
                f"No Odoo product found with default_code (SKU) '{sku}'.",
            )
        if len(rows) > 1:
            raise ErpMappingError(
                "ODOO_PRODUCT_AMBIGUOUS",
                f"Multiple Odoo products share default_code '{sku}'.",
            )
        prod = rows[0]
        uom_ref = prod.get("uom_id")
        if not isinstance(uom_ref, list) or not uom_ref:
            raise ErpMappingError(
                "ODOO_PRODUCT_NO_UOM", f"Odoo product '{sku}' has no configured uom_id."
            )
        uom_id = int(uom_ref[0])
        kind, odoo_pack_qty, _uom_name = self._lookup_uom(uom_id)
        self._product_ids[sku] = int(prod["id"])
        self._product_uom_ids[sku] = uom_id
        return ErpProductMapping(
            sku=sku,
            remote_product_id=sku,
            uom=kind,
            pack_qty=odoo_pack_qty,
        )

    def _ensure_partner_id(self, partner_ref: str) -> int:
        if partner_ref in self._partner_ids:
            return self._partner_ids[partner_ref]
        rows = self._call(
            "res.partner",
            "search_read",
            {"domain": [["ref", "=", partner_ref]], "fields": ["id"], "limit": 1},
        )
        if not rows:
            raise ErpMappingError(
                "ODOO_PARTNER_NOT_FOUND", f"Odoo partner ref '{partner_ref}' not found."
            )
        pid = int(rows[0]["id"])
        self._partner_ids[partner_ref] = pid
        return pid

    def _ensure_product_refs(self, sku: str) -> tuple[int, int]:
        if sku in self._product_ids and sku in self._product_uom_ids:
            return self._product_ids[sku], self._product_uom_ids[sku]
        rows = self._call(
            "product.product",
            "search_read",
            {"domain": [["default_code", "=", sku]], "fields": ["id", "uom_id"], "limit": 1},
        )
        if not rows:
            raise ErpMappingError("ODOO_PRODUCT_NOT_FOUND", f"Odoo SKU '{sku}' not found.")
        pid = int(rows[0]["id"])
        uid = int(rows[0]["uom_id"][0])
        self._product_ids[sku] = pid
        self._product_uom_ids[sku] = uid
        return pid, uid

    def create_draft_quote(
        self,
        payload: ErpDraftPayload,
        *,
        idempotency_key: str,
        simulate: MockSimulateMode | None = None,
    ) -> ErpRemoteDraft:
        if simulate is not None:
            raise ErpRejectedError(
                "ODOO_SIMULATE_UNSUPPORTED",
                "Simulation flags are not permitted when ERP_MODE=odoo.",
            )
        partner_id = self._ensure_partner_id(payload.partner_ref)
        currency_id = self._lookup_currency_id(payload.currency)

        order_lines: list[list[Any]] = []
        for ln in payload.lines:
            product_id, uom_id = self._ensure_product_refs(ln.sku)
            order_lines.append(
                [
                    0,
                    0,
                    {
                        "sequence": int(ln.line_no),
                        "product_id": product_id,
                        "name": (
                            f"{ln.sku} — {ln.quantity} box(es) x {ln.pack_qty} pcs "
                            f"({ln.delivered_pieces} pcs)"
                        ),
                        "product_uom_qty": float(ln.quantity),
                        "product_uom_id": uom_id,
                        "price_unit": _cents_to_eur_float(ln.unit_price_cents_box),
                        "tax_ids": [[5, 0, 0]],
                    },
                ]
            )

        vals = {
            "partner_id": partner_id,
            "client_order_ref": idempotency_key,
            "origin": payload.external_reference,
            "currency_id": currency_id,
            "order_line": order_lines,
        }
        created = self._call("sale.order", "create", {"vals_list": [vals]})
        if isinstance(created, list):
            if not created:
                raise ErpUncertainOutcomeError(
                    "ODOO_EMPTY_CREATE_RESPONSE",
                    "Odoo sale.order/create returned an empty list; reconcile before retrying.",
                )
            order_id = int(created[0])
        else:
            order_id = int(created)

        fetched = self.get_draft_quote(f"ODOO-{order_id}")
        if fetched is None:
            raise ErpUncertainOutcomeError(
                "ODOO_READBACK_MISSING",
                f"Odoo created sale.order {order_id} but read-back returned null; reconcile.",
            )
        return fetched

    def _hydrate_order(self, order: dict[str, Any]) -> ErpRemoteDraft:
        order_id = int(order["id"])
        order_name = str(order.get("name") or f"SO-{order_id}")
        partner_id = int(order["partner_id"][0])
        partner_rows = self._call(
            "res.partner",
            "search_read",
            {"domain": [["id", "=", partner_id]], "fields": ["id", "ref"], "limit": 1},
        )
        partner_ref = str(partner_rows[0].get("ref") or "") if partner_rows else ""

        currency_code = ""
        cur_ref = order.get("currency_id")
        if isinstance(cur_ref, list) and len(cur_ref) >= 2:
            currency_code = str(cur_ref[1]).strip().upper()

        line_ids = [int(x) for x in (order.get("order_line") or [])]
        raw_lines: list[dict[str, Any]] = []
        if line_ids:
            raw_lines = self._call(
                "sale.order.line",
                "search_read",
                {
                    "domain": [["id", "in", line_ids], ["display_type", "=", False]],
                    "fields": [
                        "id",
                        "sequence",
                        "product_id",
                        "product_uom_id",
                        "product_uom_qty",
                        "price_unit",
                        "price_subtotal",
                    ],
                },
            )
        raw_lines.sort(key=lambda r: (int(r.get("sequence") or 0), int(r["id"])))

        prod_ids = sorted({int(r["product_id"][0]) for r in raw_lines if r.get("product_id")})
        sku_by_prod_id: dict[int, str] = {}
        if prod_ids:
            prods = self._call(
                "product.product",
                "search_read",
                {"domain": [["id", "in", prod_ids]], "fields": ["id", "default_code"]},
            )
            for p in prods:
                sku_by_prod_id[int(p["id"])] = str(p.get("default_code") or "")

        hydrated_lines: list[dict[str, Any]] = []
        for idx, row in enumerate(raw_lines, start=1):
            pid = int(row["product_id"][0])
            sku = sku_by_prod_id.get(pid, "")
            uom_id = int(row["product_uom_id"][0])
            uom_kind, pack_qty, uom_name = self._lookup_uom(uom_id)
            qty_float = float(row["product_uom_qty"])
            qty_int = int(round(qty_float)) if abs(qty_float - round(qty_float)) < 1e-6 else -1
            seq = int(row.get("sequence") or 0)
            hydrated_lines.append(
                {
                    "line_no": seq if seq >= 1 else idx,
                    "sku": sku,
                    "remote_product_id": sku,
                    "uom": uom_kind,
                    "odoo_uom_name": uom_name,
                    "pack_qty": pack_qty,
                    "quantity": qty_int,
                    "unit_price_cents_box": _eur_to_cents(row["price_unit"]),
                    "line_total_cents": _eur_to_cents(row["price_subtotal"]),
                }
            )

        return ErpRemoteDraft(
            remote_id=f"ODOO-{order_id}",
            idempotency_key=str(order.get("client_order_ref") or ""),
            partner_ref=partner_ref,
            external_reference=str(order.get("origin") or ""),
            currency=currency_code,
            state=str(order.get("state") or ""),
            total_cents=_eur_to_cents(order.get("amount_untaxed", 0)),
            payload={
                "odoo_order_id": order_id,
                "odoo_order_name": order_name,
                "lines": hydrated_lines,
            },
        )

    def get_draft_quote(self, remote_id: str) -> ErpRemoteDraft | None:
        cleaned = remote_id.strip()
        if cleaned.upper().startswith("ODOO-"):
            cleaned = cleaned[5:]
        if not cleaned.isdigit():
            return None
        order_id = int(cleaned)
        rows = self._call(
            "sale.order",
            "search_read",
            {
                "domain": [["id", "=", order_id]],
                "fields": [
                    "id",
                    "name",
                    "partner_id",
                    "client_order_ref",
                    "origin",
                    "currency_id",
                    "state",
                    "amount_untaxed",
                    "order_line",
                ],
                "limit": 1,
            },
        )
        if not rows:
            return None
        return self._hydrate_order(rows[0])

    def find_by_idempotency_key(self, idempotency_key: str) -> ErpRemoteDraft | None:
        rows = self._call(
            "sale.order",
            "search_read",
            {
                "domain": [["client_order_ref", "=", idempotency_key]],
                "fields": [
                    "id",
                    "name",
                    "partner_id",
                    "client_order_ref",
                    "origin",
                    "currency_id",
                    "state",
                    "amount_untaxed",
                    "order_line",
                ],
                "order": "id asc",
                "limit": 5,
            },
        )
        if not rows:
            return None
        if len(rows) > 1:
            raise ErpRejectedError(
                "ODOO_DUPLICATE_CLIENT_REF",
                f"Multiple Odoo draft orders share client_order_ref '{idempotency_key}'; "
                "manual reconciliation required.",
            )
        return self._hydrate_order(rows[0])
