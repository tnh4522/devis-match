# Acceptance Evidence Q01 · Data integrity, idempotent re-ingest, and rollback

- **Result:** PASSED (on tested DB)
- **Timestamp (UTC):** `2026-12-16T04:05:44.473299+00:00`
- **Git commit:** `462c2b1` (dirty: `False`)
- **Python:** `3.14.5`
- **Database tested:** PostgreSQL (`PostgreSQL 16.16 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit`)
- **Integration modes:** `ERP_MODE=mock`, `AI_MODE=off`
- **Health check (`/health`):** HTTP `200`

## Summary
- Run 1: `SUCCEEDED` (`v1`) -> `{'catalog_versions': 1, 'customers': 2, 'products': 120, 'customer_aliases': 12}`
- Run 2 (identical data): `SKIPPED_NOOP` -> `{'catalog_versions': 1, 'customers': 2, 'products': 120, 'customer_aliases': 12}`
- Fault injection (all rejected, row counts preserved):
  - `duplicate_sku`: rejected=`True`, counts_after=`{'catalog_versions': 1, 'customers': 2, 'products': 120, 'customer_aliases': 12}`
  - `alias_missing_sku`: rejected=`True`, counts_after=`{'catalog_versions': 1, 'customers': 2, 'products': 120, 'customer_aliases': 12}`
  - `db_fk_rollback`: rejected=`True`, counts_after=`{'catalog_versions': 1, 'customers': 2, 'products': 120, 'customer_aliases': 12}`

Full JSON details are stored in `result.json`.
