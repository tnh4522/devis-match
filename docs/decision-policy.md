# Chính sách quyết định và chặn xuất (S01)

## 1. Thứ tự ưu tiên quyết định (từng dòng RFQ)

1. **Kiểm tra đầu vào kỹ thuật:** `requested <= 0`, số âm, kiểu dữ liệu hỏng, hoặc lỗi dịch vụ ngoài được xử lý ở lớp validation hoặc trạng thái kỹ thuật riêng (`TECHNICAL_ERROR`) — **không** gán thành `NO_MATCH`.
2. **Tra mã riêng theo khách (`client_ref`):**
   - Chuẩn hóa mã (cắt khoảng trắng thừa, bỏ dấu gạch/khoảng trắng nội bộ theo quy tắc chuẩn hóa, chuyển chữ hoa).
   - Tra chính xác theo `(active_catalog_version, customer_id, normalized_ref)`.
   - Nếu **có `client_ref` nhưng không tìm thấy ánh xạ** cho khách đó → dừng ngay với **`NO_MATCH`** (không thử ghép gần đúng).
   - Nếu **tìm thấy SKU ánh xạ** → so sánh **tất cả** thuộc tính kỹ thuật khách nêu (`head`, `thread_mm`, `length_mm`, `grade`) với SKU đó:
     - Có bất kỳ thuộc tính nào khác → dừng ngay với **`CONFLICT`**.
     - Tất cả khớp (hoặc khách không nêu thêm) → chốt 1 ứng viên duy nhất.
3. **Lọc danh mục khi không có `client_ref`:**
   - Lọc bảng `products` của phiên bản hiện hành theo mọi thuộc tính đã xác minh.
   - `0` ứng viên → **`NO_MATCH`**.
   - `>= 2` ứng viên (hoặc thiếu thuộc tính bắt buộc, thiếu số lượng, đơn vị mâu thuẫn) → **`CLARIFY`**.
   - Đúng `1` ứng viên → kiểm tra số lượng hợp lệ (`requested > 0`).
4. **Tính hộp nguyên và tiền (chỉ khi đã chốt đúng 1 SKU và `requested` nguyên dương):**
   - `extra = proposed - requested == 0` → **`DRAFT`**.
   - `extra > 0` → **`PACK_REVIEW`**.

> **Nguyên tắc AI:** Gợi ý chưa xác minh từ mô hình hoặc điểm xếp hạng văn bản không bao giờ được dùng để bỏ qua thuộc tính thiếu, nới lỏng ràng buộc kích thước/inox, hay biến ứng viên sai thông số thành `DRAFT`.

## 2. Năm quyết định nghiệp vụ chuẩn

| Quyết định | Điều kiện | `sku` | `pack_qty`, `boxes`, `proposed`, `extra`, `price_cents_box`, `total_cents` | `requested` | `can_export` |
|---|---|---|---|---|---|
| `NO_MATCH` | Mã riêng chưa ánh xạ hoặc 0 SKU khớp thông số | `null` | `null` | Giữ nếu đọc được | `false` |
| `CONFLICT` | Mã riêng hợp lệ nhưng mô tả mâu thuẫn ≥ 1 thuộc tính | `null` | `null` | Giữ nếu đọc được | `false` |
| `CLARIFY` | ≥ 2 SKU phù hợp, thiếu thông số/số lượng, hoặc đơn vị mâu thuẫn | `null` | `null` | Giữ nếu đọc được | `false` |
| `PACK_REVIEW` | Đúng 1 SKU, số lượng lẻ hộp (`extra > 0`) | Có | Có (phương án đề xuất) | Giữ nguyên gốc | `false` (chờ xác nhận + duyệt) |
| `DRAFT` | Đúng 1 SKU, khớp hộp nguyên (`extra == 0`) | Có | Có | Giữ nguyên gốc | `false` (chờ duyệt) |

## 3. Quy tắc để trống giá (Fail-closed pricing)

- Với `NO_MATCH`, `CONFLICT`, `CLARIFY` (và mọi lỗi kỹ thuật): `sku` và **mọi trường suy ra từ SKU** (`pack_qty`, `boxes`, `proposed`, `extra`, `price_cents_box`, `total_cents`) **bắt buộc là `null`**, không ghi `0`.
- Số lượng `requested` vẫn được trả về nếu trích xuất được số nguyên dương hợp lệ.
- Dữ liệu ứng viên bị loại hoặc đang xét chỉ xuất hiện ở mảng đối chiếu nội bộ (`candidates`), không điền vào trường giá chính thức.
- Không chấp nhận số liệu float khi tính tiền; mọi phép tính dùng số nguyên cent (`int`).

## 4. Điều kiện chặn xuất toàn phiếu (Quote-level blocking)

Trong phạm vi MVP, **một dòng chưa sẵn sàng sẽ chặn cả phiếu báo giá** (cả xuất Excel lẫn tạo nháp ERP). Một phiếu chỉ được phép:

1. **Tạo bản nháp báo giá (snapshot):**
   - Phiếu có ít nhất 1 dòng.
   - Mọi dòng đều ở trạng thái `DRAFT`, **hoặc** `PACK_REVIEW` kèm bản ghi xác nhận số lượng (`pack_consent`) còn hiệu lực, khớp đúng `sku`, `proposed`, `price_cents_box`, `total_cents` và `line_version`.
   - Không có dòng nào ở `NO_MATCH`, `CONFLICT`, `CLARIFY` hoặc `TECHNICAL_ERROR`.
2. **Phê duyệt (`approve`):**
   - Người gọi có vai trò `approver` (khác người nhập trong luồng demo).
   - Khớp `expected_version` (nếu sai → HTTP `409 Conflict`).
   - Dữ liệu chụp giá vẫn khớp phiên bản danh mục hiện hành (nếu danh mục đã đổi giá → chặn và yêu cầu tính lại / duyệt lại).
3. **Xuất Excel / gửi ERP:**
   - Phiên bản báo giá hiện hành ở trạng thái `APPROVED`.
   - Mọi kiểm tra đều thực thi ở **backend** kể cả khi gọi API trực tiếp.
   - Bất kỳ thay đổi nào về khách hàng, mã hàng, số lượng, quy cách hay đơn giá đều tăng `version` và **hủy hiệu lực** xác nhận hộp lẻ cũng như phê duyệt cũ.

## 5. Mã lý do chuẩn (`reason_code`) khởi tạo

| `reason_code` | Route đi kèm | Ý nghĩa |
|---|---|---|
| `EXACT_BOX_MATCH` | `DRAFT` | Đúng 1 SKU và số lượng chia hết cho `pack_qty`. |
| `WHOLE_BOX_CONFIRMATION_REQUIRED` | `PACK_REVIEW` | Đúng 1 SKU nhưng cần khách đồng ý làm tròn lên hộp nguyên. |
| `ALIAS_SPEC_CONFLICT` | `CONFLICT` | Thuộc tính nêu trong yêu cầu mâu thuẫn với SKU của mã riêng. |
| `UNKNOWN_CLIENT_REF` | `NO_MATCH` | Có mã riêng nhưng chưa được ánh xạ cho khách này. |
| `NO_CATALOG_MATCH` | `NO_MATCH` | Không có SKU nào khớp bộ thông số đã lọc. |
| `AMBIGUOUS_CANDIDATES` | `CLARIFY` | Còn từ 2 SKU trở lên phù hợp sau khi lọc. |
| `MISSING_SPEC_OR_QUANTITY` | `CLARIFY` | Thiếu số lượng hoặc thuộc tính cần thiết để thu hẹp. |
| `UNIT_CONFLICT` | `CLARIFY` | Số hộp và số chiếc nêu cùng lúc nhưng mâu thuẫn. |

## 6. Ba câu hỏi mẫu tiếng Pháp

- **Thiếu loại inox:** `Souhaitez-vous de l’inox A2 ou A4 ?`
- **Mâu thuẫn mã riêng:** `Votre référence V-17 correspond à l’inox A2, mais votre demande indique A4. Quelle nuance devons-nous retenir ?`
- **Lẻ hộp:** `Ces vis sont vendues par boîtes de 100. Acceptez-vous 3 boîtes, soit 300 pièces pour 36 € HT ?`
