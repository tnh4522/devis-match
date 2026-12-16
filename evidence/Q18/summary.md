# Acceptance Evidence Q18 (P1) · Odoo 19 sandbox draft quotation export

- **Result:** PASSED
- **Timestamp (UTC):** `2026-12-16T05:55:22.357789+00:00`
- **Git commit:** `8349c80` (dirty: `False`)
- **Odoo target:** `19.0-20261215` (`odoo_sandbox`, local Docker Community sandbox)
- **Protocol:** Odoo 19 External JSON-2 API (`POST /json/2/<model>/<method>`)

## Summary
- Exported approved 2-line Nord quote (`60.00 EUR HT`) in a single atomic `sale.order/create` call: HTTP `201`, `remote_id=ODOO-2` (Odoo `S00002`, `state=draft`).
- Read-back verified partner `ERP-PARTNER-NORD`, currency `EUR`, total `6000` cents (`60.00 EUR HT`), and 2 separate box-based lines: `3` × `Box of 100` (`CHC-06-020-A2`) and `2` × `Box of 100` (`CHC-06-020-A2`).
- Replay with identical idempotency key (`200`): returned exact same `ODOO-2`; direct Odoo query confirmed strictly `1` draft order exists for that key.
- Same key with modified payload rejected: HTTP `409` (`IDEMPOTENCY_PAYLOAD_MISMATCH`).
- Mock `simulate` flag rejected in `ERP_MODE=odoo`: HTTP `422`.
- Draft only (`state=draft`): never confirmed or emailed. Standard Odoo 19 `client_order_ref` has no server-side unique constraint without a custom addon.

Full JSON details are stored in `result.json` (zero credentials recorded).
