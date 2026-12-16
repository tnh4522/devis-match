# Acceptance Evidence Q16 · One-shot independent blind test evaluation

- **Result:** PASSED
- **Run timestamp (UTC):** `2026-12-16T05:54:56.607625+00:00`
- **Git commit:** `74a0ae5` (dirty: `False`)
- **Locked config:** `config_b` (`3.0.0`), `ai_mode=off`, catalog `v1`
- **Transport:** `http` · Real AI calls: `0`
- **Latency:** p50 = `137.485` ms · p95 = `178.428` ms

## Summary (20 Synthetic Blind Holdout RFQs · `DM-041`..`DM-060`)
- ID coverage: `20/20` unique IDs (technical errors: `0`).
- **Wrong drafts:** **`0`** (release target: `0`).
- Draft precision: `7/7`.
- Correct / eligible drafts: `7/7` (target: `>= 6/7`).
- Draft rate: `7/20`.
- Exact row match (all 5 fields): `20/20`.
- Top-1 SKU accuracy: `12/12` · Recall@5: `12/12`.
- Standalone arithmetic check: `12/12`.
- Raw predictions: `evaluation\runs\locked-config-b-test.jsonl`.

Full JSON details are stored in `result.json` and the independent scorer report.
