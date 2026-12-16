# Acceptance Evidence Q12 · Concurrent optimistic locking on version 3

- **Result:** PASSED
- **Timestamp (UTC):** `2026-12-16T05:05:33.958209+00:00`
- **Git commit:** `42436d3` (dirty: `False`)
- **Database:** `postgresql`

## Summary
- Two simultaneous saves on `version=3`: `['conflict', 'ok']` (exactly one succeeded).
- Stale approval of `version=3` quote: HTTP `409`.
- Total preserved append-only audit events: `5`.

Full JSON details are stored in `result.json`.
