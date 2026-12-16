# Acceptance Evidence Q14 · Export authorization guards and safe XLSX intake

- **Result:** PASSED
- **Timestamp (UTC):** `2026-12-16T05:21:25.102501+00:00`
- **Git commit:** `5668dce` (dirty: `False`)
- **Database:** `postgresql`

## Summary
- Wrong-column XLSX rejected: HTTP `422`.
- Formula-cell XLSX rejected: HTTP `422` (flagged rows `[2, 3]`).
- Direct XLSX export before approval: HTTP `409`; direct ERP export before approval: HTTP `409`.
- After approval, XLSX downloaded cleanly and verified at **`60 EUR`**.

Full JSON details are stored in `result.json`.
