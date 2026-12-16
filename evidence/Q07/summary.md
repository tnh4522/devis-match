# Acceptance Evidence Q07 · Whole-box quantity and pricing (all 24 priced dev rows)

- **Result:** PASSED
- **Timestamp (UTC):** `2026-12-16T04:23:34.291791+00:00`
- **Git commit:** `c3d456b` (dirty: `False`)
- **Configuration:** `baseline_a` (`2.0.0`) · Catalog: `v1`
- **Endpoint:** `http://localhost:8000`

## Summary
- `DM-001`: `PACK_REVIEW` · `3600` cents (`36.00 EUR HT`)
- `DM-002`: `DRAFT` · `4500` cents (`45.00 EUR HT`)
- `DM-009`: `DRAFT` · `2400` cents (`24.00 EUR HT`)
- Standalone arithmetic check: `24/24` priced dev rows passed.
- Full `dev` (40 rows): wrong drafts = `0`, exact row match = `40/40`.

Full JSON details are stored in `result.json`.
