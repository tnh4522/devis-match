# Báo cáo chấm điểm độc lập · `challenge`

- **Thời điểm chấm (UTC):** `2026-12-16T04:47:38.334985+00:00`
- **Tệp dự đoán:** `config-c-mock-challenge.jsonl`
- **Cấu hình:** `config_c` (`3.0.0`)
- **Phiên bản danh mục:** `v1`
- **Git commit:** `0e36e9f` (dirty: `True`)
- **Chế độ gọi:** `asgi_inprocess` · AI thật: `0`
- **Độ trễ:** p50 = `56.085` ms · p95 = `116.339` ms

## Chỉ số tổng hợp

| Chỉ số | Kết quả |
|---|---|
| **Nháp sai (Wrong drafts)** | **`0`** |
| Độ chính xác của nháp | 1/1 (100.0%) |
| Khả năng xử lý dòng đủ điều kiện | 1/2 (50.0%) |
| Tỷ lệ lập nháp | 1/12 (8.3%) |
| Đúng cả dòng (5 trường) | 11/12 (91.7%) |
| Đúng SKU Top-1 | 3/4 (75.0%) |
| Recall@5 | 4/4 (100.0%) |
| Lỗi kỹ thuật / HTTP | `0` |
| Độ đúng số học (độc lập) | 4/4 (100.0%) |

## Phân bố quyết định (`route`)

- Kỳ vọng: `{'CLARIFY': 3, 'CONFLICT': 3, 'DRAFT': 2, 'NO_MATCH': 2, 'PACK_REVIEW': 2}`
- Dự đoán: `{'CLARIFY': 4, 'CONFLICT': 3, 'DRAFT': 1, 'NO_MATCH': 2, 'PACK_REVIEW': 2}`

## Danh sách ca sai (1)

| ID | Nháp sai? | `reason_code` | Sai lệch |
|---|---|---|---|
| `CH-003` | `False` | `MISSING_HEAD` | `{"route": {"expected": "DRAFT", "predicted": "CLARIFY"}, "sku": {"expected": "CHC-06-020-A2", "predicted": null}, "proposed": {"expected": 200, "predicted": null}, "total_cents": {"expected": 2400, "predicted": null}}` |
