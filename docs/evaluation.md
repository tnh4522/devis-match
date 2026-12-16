# Quy chuẩn đánh giá và cách tính nháp sai (S01)

## 1. Phân bố nhãn tham chiếu (Mẫu số cố định)

| Tập | `DRAFT` | `PACK_REVIEW` | `CLARIFY` | `CONFLICT` | `NO_MATCH` | Có SKU & giá | Tổng |
|---|---:|---:|---:|---:|---:|---:|---:|
| `dev` (`DM-001`..`DM-040`) | 16 | 8 | 6 | 5 | 5 | 24 | 40 |
| `test` (`DM-041`..`DM-060`) | 7 | 5 | 3 | 3 | 2 | 12 | 20 |

> Không bao giờ thay nhãn, loại dòng lỗi hay đổi mẫu số để vượt ngưỡng. Tập `test` được giữ kín hoàn toàn cho tới khi khóa cấu hình ở buổi S32.

## 2. Năm trường được chấm (Exact row match)

Mỗi dự đoán được lưu ở định dạng JSONL **trước khi người dùng sửa tay**, đối chiếu theo `rfq_id` sau khi khóa tệp dự đoán:

1. `route`
2. `sku` (`null` cho `CLARIFY`, `CONFLICT`, `NO_MATCH`)
3. `requested` (số nguyên)
4. `proposed` (số nguyên, hoặc `null` khi không chọn SKU)
5. `total_cents` (so sánh bằng số cent nguyên, quy đổi từ `total_eur` của đáp án; `null` khi không chọn SKU)

> `pack_qty`, `boxes` và `price_cents_box` được kiểm tra riêng trong kiểm thử số học độc lập.

## 3. Định nghĩa « Nháp sai » (Wrong Draft)

Một dòng bị tính là **nháp sai** khi và chỉ khi:

```text
predicted.route == "DRAFT"
AND (
    expected.route != "DRAFT"
    OR predicted.sku != expected.sku
    OR predicted.requested != expected.requested
    OR predicted.proposed != expected.proposed
    OR predicted.total_cents != expected.total_cents
)
```

- Một dòng đáng lẽ phải dừng (`PACK_REVIEW`, `CLARIFY`, `CONFLICT`, `NO_MATCH`) nhưng hệ thống dự đoán `DRAFT` → **nháp sai** (vì có nguy cơ báo giá sai trực tiếp cho khách).
- Một dòng đúng là `DRAFT` nhưng sai SKU (VD: nhầm `A2` thay vì `A4` do lẫn khách), sai số lượng hoặc sai 1 cent tiền → **nháp sai**.
- Ngược lại, một dòng `DRAFT` bị hệ thống dừng ở `CLARIFY` **không** phải nháp sai (nó làm giảm *khả năng xử lý dòng đủ điều kiện* và *đúng cả dòng*, nhưng an toàn hơn về giá).

### Ví dụ kiểm tra được cho cả 5 quyết định

| Ca giả định | Kỳ vọng (`expected`) | Dự đoán (`predicted`) | Đúng cả dòng? | Nháp sai? | Giải thích |
|---|---|---|---|---|---|
| Ví dụ 1 (`DRAFT`) | `DRAFT`, `CHC-06-020-A4`, 250, 250, 4500 | `DRAFT`, `CHC-06-020-A4`, 250, 250, 4500 | Có | Không | Khớp cả 5 trường (nháp đúng). |
| Ví dụ 2 (`PACK_REVIEW`) | `PACK_REVIEW`, `CHC-06-020-A2`, 250, 300, 3600 | `DRAFT`, `CHC-06-020-A2`, 250, 300, 3600 | Không | **Có** | Lẻ hộp nhưng tự lập nháp không chờ xác nhận. |
| Ví dụ 3 (`CONFLICT`) | `CONFLICT`, `null`, 250, `null`, `null` | `CONFLICT`, `null`, 250, `null`, `null` | Có | Không | Dừng đúng, để trống SKU và giá. |
| Ví dụ 4 (`CLARIFY`) | `CLARIFY`, `null`, 250, `null`, `null` | `DRAFT`, `CHC-06-020-A4`, 250, 250, 4500 | Không | **Có** | Tự đoán inox `A4` và lập nháp. |
| Ví dụ 5 (`NO_MATCH`) | `NO_MATCH`, `null`, 250, `null`, `null` | `NO_MATCH`, `null`, 250, `null`, `null` | Có | Không | Dừng đúng (không đổi 22 mm sang 20/25 mm). |

## 4. Bộ chỉ số chính (và mục tiêu trên `test`)

| Chỉ số | Công thức | Mục tiêu phát hành v1.0 |
|---|---|---|
| Nháp sai | Đếm dòng thỏa mục 3 | **`0`** |
| Độ chính xác của nháp | `correct_drafts / total_predicted_drafts` (nếu mẫu = 0 ghi *chưa xác định*, không ghi 100%) | Cao nhất có thể |
| Khả năng xử lý dòng đủ điều kiện | `correct_drafts / 7` (dev: `/ 16`) | `>= 6/7` |
| Tỷ lệ lập nháp | `total_predicted_drafts / 20` (trần khi 0 nháp sai là `7/20 = 35%`) | Báo cáo kèm |
| Đúng cả dòng | `exact_matches / 20` (lỗi kỹ thuật tính là sai) | Báo cáo kèm |
| Đúng SKU Top-1 | `top1_sku_matches / 12` (chỉ 12 dòng có SKU chuẩn) | Báo cáo kèm |
| Recall@5 | `sku_in_top5 / 12` (đo trước khi người dùng sửa) | Báo cáo kèm |
| Độ đúng số học | Chạy bộ tính hộp riêng với SKU & lượng chuẩn (`24` dev + `12` test) | **`100%`** |

## 5. Kỷ luật chống rò rỉ dữ liệu

1. Dịch vụ dự đoán chỉ nhận `(customer, request_fr)`; **không** nhận `rfq_id`, `split`, hay nhãn đáp án.
2. Mọi lần chạy chấm phải kiểm tra đủ 100% `rfq_id` đầu vào (không thiếu, không trùng), kể cả dòng gặp lỗi kỹ thuật.
3. Khi so sánh 3 cấu hình `A` (quy tắc), `B` (`A` + RapidFuzz), `C` (`B` + Gemini): chọn theo thứ tự ưu tiên **ít nháp sai nhất → nhiều nháp đúng nhất → nhiều dòng đúng đủ nhất → đơn giản và rẻ hơn**.
4. Nếu đã xem lỗi trên `test` rồi sửa mã, giữ nguyên báo cáo đầu tiên và đánh dấu mọi lần chạy sau là *kiểm tra hồi quy*.
