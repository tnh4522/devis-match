# Independent Evaluation Report · `test`

- **Scored at (UTC):** `2026-12-16T05:54:56.868521+00:00`
- **Predictions file:** `locked-config-b-test.jsonl`
- **Configuration:** `config_b` (`3.0.0`)
- **Catalog version:** `v1`
- **Git commit:** `74a0ae5` (dirty: `False`)
- **Transport:** `http` · Real AI calls: `0`
- **Latency:** p50 = `137.485` ms · p95 = `178.428` ms

## Summary Metrics

| Metric | Result |
|---|---|
| **Wrong drafts** | **`0`** |
| Draft precision | 7/7 (100.0%) |
| Draft recall (eligible) | 7/7 (100.0%) |
| Draft rate | 7/20 (35.0%) |
| Exact row match (5 fields) | 20/20 (100.0%) |
| Top-1 SKU accuracy | 12/12 (100.0%) |
| Recall@5 | 12/12 (100.0%) |
| Technical / HTTP errors | `0` |
| Standalone arithmetic | 12/12 (100.0%) |

## Route Distribution

- Expected: `{'CLARIFY': 3, 'CONFLICT': 3, 'DRAFT': 7, 'NO_MATCH': 2, 'PACK_REVIEW': 5}`
- Predicted: `{'CLARIFY': 3, 'CONFLICT': 3, 'DRAFT': 7, 'NO_MATCH': 2, 'PACK_REVIEW': 5}`

## Error List (0)

No errors.
