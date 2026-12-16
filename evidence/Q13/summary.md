# Acceptance Evidence Q13 · Two-line quote reconciliation and safe Excel export

- **Result:** PASSED
- **Timestamp (UTC):** `2026-12-16T05:05:33.958209+00:00`
- **Git commit:** `42436d3` (dirty: `False`)
- **Database:** `postgresql`

## Summary
- Export before approval: HTTP `409` (blocked).
- Exported `evidence/Q13/quote_sample.xlsx` read back via `openpyxl`: `2` separate lines (`36.00` + `24.00 EUR`), `5` boxes, `500` pcs, total **`60.00 EUR HT`**.
- Verified zero internal notes leaked into workbook.
- Export after post-approval price change (`12.00` -> `14.00 EUR`): HTTP `409` (blocked; approved snapshot preserved).

Full JSON details are stored in `result.json`.
