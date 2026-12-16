# Independent Evaluation Report · `dev`

- **Scored at (UTC):** `2026-12-16T04:57:15.366043+00:00`
- **Predictions file:** `config-a-dev.jsonl`
- **Configuration:** `baseline_a` (`2.0.0`)
- **Catalog version:** `v1`
- **Git commit:** `0e36e9f` (dirty: `True`)
- **Transport:** `asgi_inprocess` · Real AI calls: `0`
- **Latency:** p50 = `54.719` ms · p95 = `77.847` ms

## Summary Metrics

| Metric | Result |
|---|---|
| **Wrong drafts** | **`0`** |
| Draft precision | 16/16 (100.0%) |
| Draft recall (eligible) | 16/16 (100.0%) |
| Draft rate | 16/40 (40.0%) |
| Exact row match (5 fields) | 40/40 (100.0%) |
| Top-1 SKU accuracy | 24/24 (100.0%) |
| Recall@5 | 24/24 (100.0%) |
| Technical / HTTP errors | `0` |
| Standalone arithmetic | 24/24 (100.0%) |

## Route Distribution

- Expected: `{'CLARIFY': 6, 'CONFLICT': 5, 'DRAFT': 16, 'NO_MATCH': 5, 'PACK_REVIEW': 8}`
- Predicted: `{'CLARIFY': 6, 'CONFLICT': 5, 'DRAFT': 16, 'NO_MATCH': 5, 'PACK_REVIEW': 8}`

## Error List (0)

No errors.
