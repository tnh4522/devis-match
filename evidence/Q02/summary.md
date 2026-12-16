# Acceptance Evidence Q02 · Customer-scoped alias lookup and whole-box pricing (V-17)

- **Result:** PASSED (on tested DB)
- **Timestamp (UTC):** `2026-12-16T04:05:44.473299+00:00`
- **Git commit:** `462c2b1` (dirty: `False`)
- **Python:** `3.14.5`
- **Database tested:** PostgreSQL (`PostgreSQL 16.16 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit`)
- **Integration modes:** `ERP_MODE=mock`, `AI_MODE=off`
- **Health check (`/health`):** HTTP `200`

## Summary
- **DM-001 (Atelier Nord, 250 x V-17):** `PACK_REVIEW` · `CHC-06-020-A2` · 3 boxes (300 pcs, +50) · `3600` cents (`36.00 EUR HT`) · `can_export=False`
- **DM-002 (Atelier Sud, 250 x V-17):** `DRAFT` · `CHC-06-020-A4` · 5 boxes (250 pcs, +0) · `4500` cents (`45.00 EUR HT`) · `can_export=False`
- **DM-003 (Atelier Nord, 250 x V-17 inox A4):** `CONFLICT` · sku=`None` · total_cents=`None`
- Alternating customer switch Nord -> Sud -> Nord: CHC-06-020-A2 -> CHC-06-020-A4 -> CHC-06-020-A2

Full JSON details are stored in `result.json`.
