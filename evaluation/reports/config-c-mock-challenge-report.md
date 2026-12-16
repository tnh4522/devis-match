# Independent Evaluation Report · `challenge`

- **Scored at (UTC):** `2026-12-16T04:57:16.433446+00:00`
- **Predictions file:** `config-c-mock-challenge.jsonl`
- **Configuration:** `config_c` (`3.0.0`)
- **Catalog version:** `v1`
- **Git commit:** `0e36e9f` (dirty: `True`)
- **Transport:** `asgi_inprocess` · Real AI calls: `0`
- **Latency:** p50 = `56.085` ms · p95 = `116.339` ms

## Summary Metrics

| Metric | Result |
|---|---|
| **Wrong drafts** | **`0`** |
| Draft precision | 1/1 (100.0%) |
| Draft recall (eligible) | 1/2 (50.0%) |
| Draft rate | 1/12 (8.3%) |
| Exact row match (5 fields) | 11/12 (91.7%) |
| Top-1 SKU accuracy | 3/4 (75.0%) |
| Recall@5 | 4/4 (100.0%) |
| Technical / HTTP errors | `0` |
| Standalone arithmetic | 4/4 (100.0%) |

## Route Distribution

- Expected: `{'CLARIFY': 3, 'CONFLICT': 3, 'DRAFT': 2, 'NO_MATCH': 2, 'PACK_REVIEW': 2}`
- Predicted: `{'CLARIFY': 4, 'CONFLICT': 3, 'DRAFT': 1, 'NO_MATCH': 2, 'PACK_REVIEW': 2}`

## Error List (1)

| ID | Wrong draft? | `reason_code` | Mismatches |
|---|---|---|---|
| `CH-003` | `False` | `MISSING_HEAD` | `{"route": {"expected": "DRAFT", "predicted": "CLARIFY"}, "sku": {"expected": "CHC-06-020-A2", "predicted": null}, "proposed": {"expected": 200, "predicted": null}, "total_cents": {"expected": 2400, "predicted": null}}` |
