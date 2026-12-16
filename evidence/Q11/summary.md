# Acceptance Evidence Q11 · Whole-box consent lifecycle and price-change invalidation

- **Result:** PASSED
- **Timestamp (UTC):** `2026-12-16T05:05:33.958209+00:00`
- **Git commit:** `42436d3` (dirty: `False`)
- **Database:** `postgresql`

## Summary
- After rejection: `REJECTED`.
- After acceptance: `ACCEPTED` (`requested=250`, `proposed=300`, `consented=300`).
- After catalog price change (`12.00` -> `15.00 EUR`): `INVALIDATED`, `ready_for_quote=False`.

Full JSON details are stored in `result.json`.
