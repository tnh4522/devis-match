# Acceptance Evidence Q15 · Idempotent mock ERP export and lost-response reconciliation

- **Result:** PASSED
- **Timestamp (UTC):** `2026-12-16T05:21:25.102501+00:00`
- **Git commit:** `5668dce` (dirty: `False`)
- **Database:** `postgresql`

## Summary
- First export succeeded (`201`): `MOCK-SO-00007` (sent in `box` units: `3` boxes @ `12.00 EUR/box` + `2` boxes @ `12.00 EUR/box`).
- Replay with identical key & payload (`200`): `MOCK-SO-00007` (no duplicate created).
- Same key with modified payload: HTTP `409` (`IDEMPOTENCY_PAYLOAD_MISMATCH`).
- Lost response after remote write: HTTP `504` (`UNKNOWN`); blind retry blocked (`409`); reconcile recovered `MOCK-SO-00008` (`SUCCEEDED`).
- Total remote drafts created across all attempts for 2 quotes: `2`.

Full JSON details are stored in `result.json`.
