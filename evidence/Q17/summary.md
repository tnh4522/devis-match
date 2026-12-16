# Acceptance Evidence Q17 · Offline clean-clone and clean-DB reproducibility

- **Result:** PASSED
- **Timestamp (UTC):** `2026-12-16T05:57:09.052127+00:00`
- **Git commit:** `87eadea` (dirty: `False`)
- **Clean DB dialect:** `postgresql` · `AI_MODE=off` · `ERP_MODE=mock` · API keys: `none`

## Summary
- Cloned repository into a fresh temp directory; `.env` / `.env.odoo` present: `False`.
- Ran `alembic upgrade head` and ingested catalog from scratch: `120` SKUs, `12` aliases.
- Reproduced V-17 offline: Nord = `PACK_REVIEW` (`CHC-06-020-A2`, `36.00 EUR`), Sud = `DRAFT` (`CHC-06-020-A4`, `45.00 EUR`).
- Rebuilt 2-line Nord quote XLSX (`60 EUR`) and mock ERP draft (HTTP `201`) with zero API keys.
- Re-scored saved `locked-config-b-test.jsonl` offline: exact match with recorded report metrics = `True`.

Full JSON details are stored in `result.json`.
