from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.integrations.base import (
    ErpDraftLinePayload,
    ErpDraftPayload,
    ErpNotConfiguredError,
    ErpRejectedError,
    ErpUncertainOutcomeError,
)
from app.integrations.odoo_adapter import OdooErpAdapter


class _FakeOdooServer:
    """Minimal in-memory Odoo 19 JSON-2 responder for offline unit tests."""

    def __init__(self, *, piece_only: bool = False, fail_create_mode: str | None = None) -> None:
        self.piece_only = piece_only
        self.fail_create_mode = fail_create_mode
        self.calls: list[tuple[str, dict[str, str], dict[str, Any]]] = []
        self.orders: dict[int, dict[str, Any]] = {}
        self.lines: dict[int, dict[str, Any]] = {}
        self._next_order_id = 10
        self._next_line_id = 100

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == "bearer test-secret-key"
        assert request.headers.get("x-odoo-database") == "odoo_sandbox"
        body = json.loads(request.content.decode("utf-8"))
        self.calls.append((request.url.path, dict(request.headers), body))

        path = request.url.path
        if path == "/json/2/res.partner/search_read":
            return httpx.Response(
                200, json=[{"id": 6, "name": "Atelier Nord", "ref": "ERP-PARTNER-NORD"}]
            )
        if path == "/json/2/res.currency/search_read":
            return httpx.Response(200, json=[{"id": 125, "name": "EUR"}])
        if path == "/json/2/product.product/search_read":
            uom_ref = [1, "Units"] if self.piece_only else [32, "Box of 100"]
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 25,
                        "default_code": "CHC-06-020-A2",
                        "name": "Vis CHC M6x20 A2",
                        "uom_id": uom_ref,
                    }
                ],
            )
        if path == "/json/2/uom.uom/search_read":
            domain = body.get("domain", [])
            uid = domain[0][2] if domain else 32
            if uid == 1:
                return httpx.Response(200, json=[{"id": 1, "name": "Units", "factor": 1.0}])
            return httpx.Response(200, json=[{"id": 32, "name": "Box of 100", "factor": 100.0}])
        if path == "/json/2/sale.order/create":
            if self.fail_create_mode == "http_400":
                return httpx.Response(400, json={"message": "Invalid partner_id"})
            if self.fail_create_mode == "timeout_after_write":
                self._store_order(body["vals_list"][0])
                raise httpx.ReadTimeout("simulated read timeout")
            oid = self._store_order(body["vals_list"][0])
            return httpx.Response(200, json=[oid])
        if path == "/json/2/sale.order/search_read":
            domain = body.get("domain", [])
            matched = []
            for order in self.orders.values():
                if (
                    domain
                    and domain[0][0] == "id"
                    and order["id"] == domain[0][2]
                ) or (
                    domain
                    and domain[0][0] == "client_order_ref"
                    and order["client_order_ref"] == domain[0][2]
                ):
                    matched.append(order)
            return httpx.Response(200, json=matched)
        if path == "/json/2/sale.order.line/search_read":
            ids = set(body["domain"][0][2])
            return httpx.Response(200, json=[ln for lid, ln in self.lines.items() if lid in ids])
        return httpx.Response(404, json={"message": f"Unhandled {path}"})

    def _store_order(self, vals: dict[str, Any]) -> int:
        oid = self._next_order_id
        self._next_order_id += 1
        lids: list[int] = []
        total = 0.0
        for cmd in vals["order_line"]:
            assert cmd[0] == 0 and cmd[1] == 0
            lv = cmd[2]
            lid = self._next_line_id
            self._next_line_id += 1
            sub = round(lv["product_uom_qty"] * lv["price_unit"], 2)
            total += sub
            self.lines[lid] = {
                "id": lid,
                "sequence": lv["sequence"],
                "product_id": [lv["product_id"], "SKU"],
                "product_uom_id": [lv["product_uom_id"], "Box of 100"],
                "product_uom_qty": lv["product_uom_qty"],
                "price_unit": lv["price_unit"],
                "price_subtotal": sub,
            }
            lids.append(lid)
        self.orders[oid] = {
            "id": oid,
            "name": f"S{oid:05d}",
            "partner_id": [vals["partner_id"], "Atelier Nord"],
            "client_order_ref": vals["client_order_ref"],
            "origin": vals["origin"],
            "currency_id": [vals["currency_id"], "EUR"],
            "state": "draft",
            "amount_untaxed": round(total, 2),
            "order_line": lids,
        }
        return oid


def _sample_payload() -> ErpDraftPayload:
    return ErpDraftPayload(
        quote_id=1,
        quote_number="DM-Q-00001-V1",
        quote_version=1,
        customer_id="cust_atelier_nord",
        partner_ref="ERP-PARTNER-NORD",
        external_reference="DM-Q-00001-V1",
        currency="EUR",
        total_boxes=5,
        total_pieces=500,
        total_cents=6000,
        lines=(
            ErpDraftLinePayload(
                line_no=1,
                sku="CHC-06-020-A2",
                remote_product_id="CHC-06-020-A2",
                quantity=3,
                uom="box",
                pack_qty=100,
                delivered_pieces=300,
                unit_price_cents_box=1200,
                line_total_cents=3600,
                currency="EUR",
            ),
            ErpDraftLinePayload(
                line_no=2,
                sku="CHC-06-020-A2",
                remote_product_id="CHC-06-020-A2",
                quantity=2,
                uom="box",
                pack_qty=100,
                delivered_pieces=200,
                unit_price_cents_box=1200,
                line_total_cents=2400,
                currency="EUR",
            ),
        ),
    )


def test_from_settings_rejects_missing_credentials() -> None:
    cfg = Settings(erp_mode="odoo", odoo_url="", odoo_api_key=SecretStr(""))
    with pytest.raises(ErpNotConfiguredError):
        OdooErpAdapter.from_settings(cfg)


def test_odoo_adapter_create_and_readback_box_units() -> None:
    server = _FakeOdooServer()
    adapter = OdooErpAdapter(
        base_url="http://odoo.local",
        database="odoo_sandbox",
        api_key="test-secret-key",
        transport=httpx.MockTransport(server.handler),
    )
    assert adapter.resolve_partner("cust_atelier_nord") == "ERP-PARTNER-NORD"
    prod = adapter.resolve_product("CHC-06-020-A2", 100)
    assert prod.uom == "box" and prod.pack_qty == 100

    draft = adapter.create_draft_quote(_sample_payload(), idempotency_key="key-1")
    assert draft.remote_id == "ODOO-10"
    assert draft.state == "draft"
    assert draft.currency == "EUR"
    assert draft.total_cents == 6000
    assert draft.payload["odoo_order_name"] == "S00010"
    assert len(draft.payload["lines"]) == 2
    assert draft.payload["lines"][0]["quantity"] == 3
    assert draft.payload["lines"][0]["uom"] == "box"
    assert draft.payload["lines"][0]["unit_price_cents_box"] == 1200
    assert draft.payload["lines"][1]["quantity"] == 2

    # Ensure single atomic create call with inline order_line commands.
    create_calls = [c for c in server.calls if c[0] == "/json/2/sale.order/create"]
    assert len(create_calls) == 1
    assert len(create_calls[0][2]["vals_list"][0]["order_line"]) == 2


def test_odoo_adapter_detects_piece_only_uom() -> None:
    server = _FakeOdooServer(piece_only=True)
    adapter = OdooErpAdapter(
        base_url="http://odoo.local",
        database="odoo_sandbox",
        api_key="test-secret-key",
        transport=httpx.MockTransport(server.handler),
    )
    prod = adapter.resolve_product("CHC-06-020-A2", 100)
    assert prod.uom == "piece"


def test_odoo_adapter_maps_4xx_to_rejected_and_timeout_to_uncertain() -> None:
    bad_server = _FakeOdooServer(fail_create_mode="http_400")
    adapter_bad = OdooErpAdapter(
        base_url="http://odoo.local",
        database="odoo_sandbox",
        api_key="test-secret-key",
        transport=httpx.MockTransport(bad_server.handler),
    )
    with pytest.raises(ErpRejectedError):
        adapter_bad.create_draft_quote(_sample_payload(), idempotency_key="key-400")

    slow_server = _FakeOdooServer(fail_create_mode="timeout_after_write")
    adapter_slow = OdooErpAdapter(
        base_url="http://odoo.local",
        database="odoo_sandbox",
        api_key="test-secret-key",
        transport=httpx.MockTransport(slow_server.handler),
    )
    with pytest.raises(ErpUncertainOutcomeError):
        adapter_slow.create_draft_quote(_sample_payload(), idempotency_key="key-timeout")

    # Reconciliation finds the order by client_order_ref.
    found = adapter_slow.find_by_idempotency_key("key-timeout")
    assert found is not None
    assert found.remote_id == "ODOO-10"
