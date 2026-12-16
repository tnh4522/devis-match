# Acceptance Evidence Q03 · Quantity conversion and invalid quantity rejection

- **Result:** PASSED
- **Timestamp (UTC):** `2026-12-16T04:23:34.291791+00:00`
- **Git commit:** `c3d456b` (dirty: `False`)
- **Configuration:** `baseline_a` (`2.0.0`) · Catalog: `v1`
- **Endpoint:** `http://localhost:8000`

## Summary
- `DM-017` (`4 boîtes de 50`): requested=`200`
- `DM-018` (`2 boîtes de 100`): requested=`200`
- `DM-031` (`1 000 pièces`): requested=`1000`
- Zero and negative cases: `0 vis réf. V-17.` -> HTTP `422`, `-50 pièces réf. V-17.` -> HTTP `422`, `B-04, quantité 0.` -> HTTP `422`

Full JSON details are stored in `result.json`.
