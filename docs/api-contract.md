# Hợp đồng API (Tuần 2 · Bản A)

Tất cả endpoint trả `application/json`, mã hóa `UTF-8`. Toàn bộ số tiền tính bằng **số cent nguyên EUR trước thuế (HT)**. Không yêu cầu khóa API ngoài (`ERP_MODE=mock`, `AI_MODE=off`).

## 1. Hệ thống & danh mục

### `GET /health`
- `200 OK`: `{"status": "ok", "database": "ok", "erp_mode": "mock", "ai_mode": "off"}`
- `503 Service Unavailable`: `{"status": "degraded", "database": "error", ...}` (không lộ chuỗi kết nối).

### `GET /customers`
- `200 OK`:
```json
[
  {"id": "cust_atelier_nord", "display_name": "Atelier Nord"},
  {"id": "cust_atelier_sud", "display_name": "Atelier Sud"}
]
```

## 2. Tiếp nhận và phân tích RFQ

### `POST /rfqs`
Tạo phiếu RFQ mới gắn với **đúng một khách hàng** và phiên bản danh mục đang `is_active = true`.

- **Body:** Truyền **đúng một** trong hai trường `raw_text` (tách theo xuống dòng, bỏ dòng trống, không tự bỏ câu khó) hoặc `lines` (mảng chuỗi). Tối đa **50 dòng**.
```json
{
  "customer_id": "cust_atelier_nord",
  "raw_text": "Bonjour, merci de chiffrer 250 vis réf. V-17.",
  "source": "text",
  "notes": null
}
```
- **Phản hồi:**
  - `201 Created`: `RfqDetailResponse` (`latest_run: null`, `can_export: false`).
  - `404 Not Found`: `customer_id` không tồn tại.
  - `422 Unprocessable Content`: thiếu/trùng cả `raw_text` và `lines`, dòng rỗng, hoặc vượt 50 dòng.
  - `503 Service Unavailable`: chưa có phiên bản danh mục nào được kích hoạt.

### `POST /rfqs/{rfq_id}/analyze`
Chạy bộ ghép mã theo quy tắc **Bản A (`baseline_a`)** cho toàn bộ dòng của RFQ, lưu `match_runs` (`is_initial = true` cho lần chạy đầu tiên) và `line_decisions`.

- **Phản hồi:**
  - `200 OK`: `MatchRunResponse` gồm `decisions[]` theo thứ tự `line_no`, `blocked_lines_count`, và `can_export: false` (chỉ mở sau khi phê duyệt ở Tuần 4).
  - `404 Not Found`: không tìm thấy `rfq_id`.
  - `422 Unprocessable Content`: phát hiện số lượng `0` hoặc số âm (không gán thành `NO_MATCH`):
    ```json
    {
      "detail": "Invalid quantity detected in RFQ line(s).",
      "errors": [
        {
          "line_no": 1,
          "raw_value": 0,
          "source_text": "0 vis",
          "start": 0,
          "end": 5,
          "reason": "quantity_must_be_positive"
        }
      ]
    }
    ```

#### Ví dụ một phần tử `decisions[0]` (DM-001 · Atelier Nord)
```json
{
  "id": 1,
  "rfq_line_id": 1,
  "line_no": 1,
  "request_fr": "Bonjour, merci de chiffrer 250 vis réf. V-17.",
  "customer": "Atelier Nord",
  "customer_id": "cust_atelier_nord",
  "catalog_version": "v1",
  "route": "PACK_REVIEW",
  "reason_code": "WHOLE_BOX_CONFIRMATION_REQUIRED",
  "client_ref": "V-17",
  "sku": "CHC-06-020-A2",
  "requested": 250,
  "pack_qty": 100,
  "boxes": 3,
  "proposed": 300,
  "extra": 50,
  "price_cents_box": 1200,
  "total_cents": 3600,
  "currency": "EUR",
  "approval_required": true,
  "can_export": false,
  "clarification_question_fr": "Ces vis sont vendues par boîtes de 100. Acceptez-vous 3 boîtes, soit 300 pièces pour 36 € HT ?",
  "evidence": [
    {"field": "client_ref", "value": "V-17", "source_text": "V-17", "start": 40, "end": 44, "method": "regex"},
    {"field": "requested", "value": 250, "source_text": "250 vis", "start": 27, "end": 34, "method": "regex"}
  ],
  "candidates": [{"sku": "CHC-06-020-A2", "...": "..."}],
  "conflicts": [],
  "missing_fields": []
}
```

### `GET /rfqs/{rfq_id}`
Trả lại thông tin RFQ, danh sách `lines` gốc và `latest_run` gần nhất (nếu đã phân tích).
