# Phác thảo luồng màn hình cho nhân viên báo giá (S01)

## 1. Tổng quan luồng làm việc

```mermaid
flowchart LR
    A["1. Nouvelle demande<br/>Chọn khách + dán email/XLSX"] --> B["2. Vérification des lignes<br/>Xem câu gốc, bằng chứng, xử lý chặn"]
    B --> C{"Mọi dòng sẵn sàng?"}
    C -- "Chưa (CONFLICT / NO_MATCH / CLARIFY / PACK_REVIEW chưa xác nhận)" --> B
    C -- "Đủ điều kiện" --> D["3. Devis<br/>Chụp giá, duyệt, xuất Excel / ERP"]
```

## 2. Màn hình 1 — `Nouvelle demande` (Tiếp nhận)

```text
+-----------------------------------------------------------------------+
| DevisMatch  |  Nouvelle demande   Vérification   Devis   [Role: Sales]|
+-----------------------------------------------------------------------+
| Client (bắt buộc) : [ v  Atelier Nord (cust_atelier_nord) ]           |
| Nguồn             : (o) Dán văn bản   ( ) Nhập XLSX mẫu               |
|                                                                       |
| +-------------------------------------------------------------------+ |
| | Bonjour, merci de chiffrer 250 vis réf. V-17.                     | |
| | Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.                 | |
| +-------------------------------------------------------------------+ |
|                                                                       |
| Xem trước tách dòng (chỉnh sửa được, không tự bỏ câu khó):            |
|  #1 | Bonjour, merci de chiffrer 250 vis réf. V-17.        [Gộp/Tách] |
|  #2 | Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.    [Gộp/Tách] |
| Ghi chú cấp phiếu (lời chào / điều kiện chung): ...                   |
|                                                                       |
|                                            [ Analyser la demande -> ] |
+-----------------------------------------------------------------------+
```

- **Quy tắc nhập XLSX:** 2 cột `line_no`, `request_fr`; tối đa 1 MB và 50 dòng; từ chối ô công thức, `line_no` lặp và dòng sản phẩm rỗng.

## 3. Màn hình 2 — `Vérification des lignes` (Đối chiếu & xử lý ngoại lệ)

```text
+-----------------------------------------------------------------------+
| RFQ #12 · Atelier Nord · Danh mục v1 · Phiên bản phiếu: v1            |
| Trạng thái phiếu: BLOCKED (1/2 dòng cần xử lý)                        |
| Bộ lọc: [Tất cả (2)] [Bị chặn (1)] [PACK_REVIEW (1)] [DRAFT (1)]      |
+-------------------------------+---------------------------------------+
| Danh sách dòng                | Chi tiết dòng #1                      |
|                               |                                       |
| > #1 [PACK_REVIEW]            | Câu gốc (nguyên văn):                 |
|   250 vis réf. V-17           | "Bonjour, merci de chiffrer [250] vis |
|   CHC-06-020-A2 · 36,00 €     |  réf. [V-17]."                        |
|   (+50 pcs chờ xác nhận)      |                                       |
|                               | Trường trích xuất & căn cứ:           |
|   #2 [DRAFT]                  |  - client_ref: V-17  ("réf. V-17")    |
|   200 vis CHC M6x20 A2        |  - requested : 250   ("250 vis")      |
|   CHC-06-020-A2 · 24,00 €     |  - alias     : CHC-06-020-A2 (Nord)   |
|                               |                                       |
|                               | Lý do dừng:                           |
|                               |  WHOLE_BOX_CONFIRMATION_REQUIRED      |
|                               |  (Hộp 100 chiếc; 250 lẻ 50 chiếc)     |
|                               |                                       |
|                               | Số lượng & giá (tách biệt):           |
|                               |  Yêu cầu gốc : 250 pcs                |
|                               |  Đề xuất     : 3 boîtes = 300 pcs     |
|                               |  Chênh lệch  : +50 pcs                |
|                               |  Đơn giá hộp : 12,00 € HT             |
|                               |  Thành tiền  : 36,00 € HT             |
|                               |                                       |
|                               | Câu hỏi mẫu tiếng Pháp: [Sao chép]    |
|                               | "Ces vis sont vendues par boîtes de   |
|                               |  100. Acceptez-vous 3 boîtes, soit    |
|                               |  300 pièces pour 36 € HT ?"           |
|                               |                                       |
|                               | Panel Confirmation du conditionnement:|
|                               |  Nguồn phản hồi: [Email client ngày..] |
|                               |  Số lượng đồng ý: [300]               |
|                               |  [Xác nhận 300 pcs] [Khách từ chối]   |
+-------------------------------+---------------------------------------+
| Ứng viên khác / bị loại (chỉ hiện nội bộ):                            |
|  - Nếu CONFLICT/CLARIFY: liệt kê ứng viên còn lại & thuộc tính loại   |
|  - Lịch sử thay đổi (append-only): thời gian, người sửa, lý do        |
+-----------------------------------------------------------------------+
```

## 4. Hành động hợp lệ theo từng trạng thái dòng

| Trạng thái dòng | Hành động cho **Sales** | Hành động cho **Approver** | Góp phần chặn xuất phiếu? |
|---|---|---|---|
| `NO_MATCH` | Bổ sung thông số có nguồn / chọn lại SKU thủ công có lý do | Chỉ xem | **Có** |
| `CONFLICT` | Ghi nhận câu trả lời của khách (chọn thuộc tính giữ lại) hoặc chọn SKU có lý do; chạy lại quy tắc | Chỉ xem | **Có** |
| `CLARIFY` | Điền thuộc tính còn thiếu (có nguồn) / chọn ứng viên có lý do; chạy lại quy tắc | Chỉ xem | **Có** |
| `PACK_REVIEW` (chưa xác nhận) | Ghi nhận khách đồng ý `proposed` (kèm nguồn) hoặc từ chối / đổi `requested` | Chỉ xem | **Có** |
| `PACK_REVIEW` (đã xác nhận còn hiệu lực) | Đổi dữ liệu sẽ tự hủy xác nhận cũ và tăng `version` | Duyệt ở màn hình `Devis` | Không |
| `DRAFT` | Chỉnh sửa có lý do (tăng `version`, tính lại) | Duyệt ở màn hình `Devis` | Không |
| `TECHNICAL_ERROR` | Chạy lại phân tích sau khi khắc phục lỗi | Chỉ xem | **Có** |

## 5. Màn hình 3 — `Devis` (Phê duyệt & xuất)

- Hiển thị bảng chụp báo giá: `Référence`, `Désignation`, `Conditionnement`, `Nb de boîtes`, `Quantité livrée`, `Prix HT / boîte`, `Total HT` và tổng EUR trước thuế.
- Giữ từng dòng nguồn riêng (không tự gộp hai dòng cùng SKU như `DM-001` và `DM-009`).
- Hiển thị phiên bản danh mục đã chụp (`catalog_version`) và cảnh báo nếu danh mục hiện hành đã đổi giá trước khi xuất.
- Nút **Approuver** chỉ bật cho vai trò **Approver** (và backend bắt buộc kiểm tra lại quyền + `expected_version`).
- Nút **Exporter Excel (.xlsx)** và **Créer brouillon ERP** chỉ hoạt động sau khi phiên bản hiện hành đã được phê duyệt.
- Không hiển thị trong tệp xuất: giá vốn, ghi chú nội bộ, điểm xếp hạng AI, ứng viên bị loại.
