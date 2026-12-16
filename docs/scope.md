# Phạm vi dự án DevisMatch (S01)

## 1. Bối cảnh và người dùng chính

- **Người dùng chính:** Nhân viên kinh doanh nội bộ (adv / inside sales) của một nhà phân phối vít inox tại Pháp, cùng người phê duyệt báo giá trong luồng demo.
- **Bài toán cốt lõi:** Nhận yêu cầu báo giá (RFQ) bằng tiếng Pháp từ email hoặc bảng tính, tra cứu mã hàng riêng theo từng khách, kiểm tra thông số kỹ thuật, tính số hộp nguyên và trình báo giá nháp cho người duyệt kèm căn cứ truy nguyên cho từng dòng.
- **Câu hỏi mở đầu demo:**
  > *« Deux clients demandent 250 vis V-17. Pourquoi l’un reçoit-il un devis de 45 € et l’autre une demande de confirmation ? »*
- **Bản chất dữ liệu:** Toàn bộ tên khách hàng, SKU, mã riêng, đơn giá và 60 dòng RFQ đều là dữ liệu giả lập (synthetic) dùng cho mục đích phát triển, kiểm thử và portfolio.

## 2. Phạm vi MVP và giới hạn

### Trong phạm vi MVP
- Chọn **một khách hàng** cho mỗi phiếu RFQ từ danh sách (không đoán khách từ văn bản).
- Tiếp nhận yêu cầu tiếng Pháp theo hai cách: dán văn bản theo dòng hoặc nhập tệp XLSX theo mẫu riêng (`line_no`, `request_fr`, tối đa 1 MB và 50 dòng trong bản demo).
- Tìm SKU qua bộ quy tắc (ưu tiên mã riêng theo khách đã xác minh, sau đó lọc danh mục theo thông số) kèm đoạn văn bản bằng chứng.
- Xử lý ngoại lệ theo 5 quyết định chuẩn, ghi nhận xác nhận số lượng hộp lẻ của khách, lưu lịch sử duyệt bất biến (append-only) và kiểm soát phiên bản lạc quan (`expected_version`, trả HTTP 409 khi xung đột).
- Xuất báo giá Excel tiếng Pháp (chỉ cho phiên bản đã duyệt, chống formula injection, không lộ giá vốn/ghi chú nội bộ/điểm AI).
- Tích hợp ERP qua hợp đồng chung, mặc định `ERP_MODE=mock` với khóa chống trùng (idempotency key) và đối soát sau lỗi.
- Toàn bộ đơn giá tính **theo hộp nguyên**, bằng **EUR trước thuế (HT)**, lưu trữ nội bộ dưới dạng **số cent nguyên** (`price_cents_box`).

### Thử nghiệm có điều kiện (có thể tắt độc lập)
- Gọi **Gemini API** thật trên dữ liệu giả (Structured Outputs) để trích xuất trường khó đọc — tắt mặc định, không cho mô hình suy ra khách, SKU quyết định, giá hay quyền duyệt.
- Tích hợp **Odoo 19** trên môi trường thử nghiệm (sandbox) qua External JSON-2 — chỉ chạy nếu có DB thử và quyền phù hợp.
- Tìm kiếm bằng embedding — chỉ thử nếu phân tích lỗi trên dev cho thấy nhân viên bỏ sót ứng viên do từ đồng nghĩa.

### Ngoài phạm vi MVP (để sau)
- PDF scan, OCR, đồng bộ hộp thư tự động.
- Cập nhật tồn kho, chiết khấu theo hợp đồng/ngày hiệu lực, thuế VAT, phí vận chuyển, đa tiền tệ.
- Gửi email tự động cho khách, xác nhận đơn hàng (Sales Order), huấn luyện mô hình riêng.
- Hàng đợi phân tán (chỉ xem xét sau khi đo được nhu cầu thực).

## 3. Phân nhóm trường dữ liệu từ `DevisMatch-Data-Kit.xlsx`

### A. Nhóm khách hàng (Customer)
| Trường nguồn | Bảng đích dự kiến | Kiểu & quy tắc |
|---|---|---|
| `customer` (Aliases, RFQ) | `customers.display_name` | Chuỗi hiển thị duy nhất. Không dùng làm khóa ngoại lâu dài. |
| *(sinh ổn định khi chuẩn bị)* | `customers.id` | Khóa chính ổn định dạng slug (`cust_atelier_nord`, `cust_atelier_sud`). |
| `client_ref` (Aliases) | `customer_aliases.raw_ref` / `normalized_ref` | Mã riêng chỉ có hiệu lực cho **đúng khách** và **đúng phiên bản danh mục**. Hiện có 2 khách × 6 mã trùng tên (`V-17`, `B-04`, `K-12`, `D-21`, `R-08`, `S-34`) = 12 ánh xạ. |

### B. Nhóm sản phẩm (Product / Catalog)
Tổng cộng **120 SKU** = 3 loại đầu × 4 cỡ ren × 5 chiều dài × 2 loại inox (1 cấu hình ↔ 1 SKU duy nhất trong mỗi phiên bản danh mục).

| Trường nguồn | Bảng đích dự kiến | Miền giá trị hợp lệ |
|---|---|---|
| `sku` | `products.sku` | Chuỗi định danh duy nhất trong phiên bản danh mục, VD: `CHC-06-020-A2`. |
| `name_fr` | `products.name_fr` | Mô tả chuẩn tiếng Pháp, VD: *Vis à tête cylindrique à six pans creux M6 × 20 mm inox A2*. |
| `head` | `products.head` | `CHC`, `TH`, `FHC`. |
| `thread_mm` | `products.thread_mm` | Số nguyên dương (`4`, `5`, `6`, `8`). |
| `length_mm` | `products.length_mm` | Số nguyên dương (`12`, `16`, `20`, `25`, `30`). |
| `grade` | `products.grade` | `A2`, `A4`. Không bao giờ tự điền `A2` khi văn bản chỉ ghi « inox ». |

### C. Nhóm số lượng & quy cách đóng gói (Quantity)
| Trường | Nguồn / vai trò | Quy tắc |
|---|---|---|
| `pack_qty` | `Catalog` | Số chiếc mỗi hộp nguyên (`> 0`). Trong bộ giả lập: `50` hoặc `100`. |
| `requested` | Trích xuất từ `request_fr` | Số chiếc khách yêu cầu (nguyên dương). **Không bao giờ ghi đè** khi làm tròn hộp. |
| `boxes` | Tính toán | Số hộp nguyên tối thiểu đủ `requested`: `ceil(requested / pack_qty)`. |
| `proposed` | Tính toán | Tổng số chiếc đề xuất bán: `boxes * pack_qty`. |
| `extra` | Tính toán | Chênh lệch: `proposed - requested` (`>= 0`). |
| `consented_qty` | `review_events` (Tuần 4) | Số chiếc khách xác nhận đồng ý mua (lưu tách biệt với `requested` và `proposed`). |

### D. Nhóm tiền tệ & giá bán (Pricing)
| Trường | Nguồn / vai trò | Quy tắc |
|---|---|---|
| `price_eur_box` | `Catalog` | Đơn giá EUR/hộp trước thuế trong tệp nguồn. Lưu ý: XML Excel có thể lưu sai số nhị phân IEEE-754 (VD: `8.800000000000001`); bộ tách chuẩn hóa bằng biểu diễn thập phân ngắn nhất rồi kiểm tra khớp đúng đến 1 cent (2 chữ số thập phân). |
| `price_cents_box` | `products.price_cents_box` | Số nguyên dương tính bằng cent (VD: `12 €` → `1200`, `8.80 €` → `880`). |
| `total_cents` | Tính toán | `boxes * price_cents_box`. Trống (`null`) khi chưa chọn được SKU duy nhất. |
| `currency` | Cố định | `EUR` (HT — Hors Taxes). |

### E. Phân quyền đọc các trang trong Data Kit
- **Ứng dụng runtime (`backend/app/`)**: Chỉ đọc bảng đã nạp từ `Catalog`, `Aliases` và `customers` đã tách. **Tuyệt đối không đọc** trang `Expected`, `Score`, `rfq_test` hay workbook gốc `DevisMatch-Data-Kit.xlsx`.
- **Bộ chạy thí nghiệm**: Chỉ đọc `RFQ` (cặp `customer` và `request_fr`, tách riêng `dev` DM-001..DM-040 và `test` DM-041..DM-060), giữ `rfq_id` ở ngoài dịch vụ.
- **Bộ chấm độc lập**: Chỉ đọc `Expected` sau khi tệp dự đoán JSONL đã được lưu và khóa.

## 4. Quét nhanh 10 dòng RFQ `dev` đầu tiên (DM-001 đến DM-010)

| ID | Khách | Câu gốc tiếng Pháp | Điểm nghiệp vụ đáng chú ý |
|---|---|---|---|
| DM-001 | Atelier Nord | `Bonjour, merci de chiffrer 250 vis réf. V-17.` | Mã riêng `V-17` của Nord → `CHC-06-020-A2` (hộp 100), lẻ hộp → `PACK_REVIEW`. |
| DM-002 | Atelier Sud | `Bonjour, merci de chiffrer 250 vis réf. V-17.` | Cùng câu, mã `V-17` của Sud → `CHC-06-020-A4` (hộp 50), chẵn hộp → `DRAFT`. |
| DM-003 | Atelier Nord | `Devis pour 250 vis réf. V-17 en inox A4, svp.` | `V-17` (A2) mâu thuẫn mô tả `A4` → `CONFLICT`. |
| DM-004 | Atelier Sud | `Devis pour 250 vis réf. V-17 en inox A4, svp.` | `V-17` (A4) khớp mô tả `A4` → `DRAFT`. |
| DM-005 | Atelier Nord | `Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?` | Thiếu loại inox (A2 hay A4), còn 2 SKU → `CLARIFY`. |
| DM-006 | Atelier Sud | `Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?` | Tương tự DM-005 (không dùng mã riêng) → `CLARIFY`. |
| DM-007 | Atelier Nord | `Merci de chiffrer 250 vis CHC M6 × 22 en inox A2.` | Chiều dài 22 mm không có trong danh mục → `NO_MATCH`. |
| DM-008 | Atelier Sud | `Merci de chiffrer 250 vis CHC M6 × 22 en inox A2.` | Tương tự DM-007 → `NO_MATCH`. |
| DM-009 | Atelier Nord | `Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.` | Đủ thông số, 1 SKU, chẵn 2 hộp 100 → `DRAFT`. |
| DM-010 | Atelier Sud | `Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.` | Tương tự DM-009 (không phụ thuộc khách) → `DRAFT`. |

## 5. Quyết định nhánh ERP (cập nhật Tuần 1)

- **Chế độ mặc định:** `ERP_MODE=mock`.
- **Trạng thái Odoo 19:** Chưa có cơ sở dữ liệu sandbox hay khóa truy cập External JSON-2 tại thời điểm Tuần 1.
- **Cam kết công bố:** Nếu đến S31 vẫn chưa có sandbox Odoo 19 có quyền API hợp lệ (gói Custom theo tài liệu Odoo 19), ca `Q18` sẽ được ghi nhận là **Chưa có quyền** và README sẽ nêu rõ: *« ERP integration tested against a mock adapter »*.
