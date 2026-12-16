# Tính tay các ca mẫu (S01)

Tài liệu này tính tay 6 ca cốt lõi (`DM-001`, `DM-002`, `DM-003`, `DM-005`, `DM-007`, `DM-009`) và đối chiếu khi đổi khách hàng hoặc loại inox. Toàn bộ số tiền tính theo **EUR trước thuế (HT)** bằng số cent nguyên.

## Công thức tham chiếu

```text
boxes           = (requested + pack_qty - 1) // pack_qty
proposed        = boxes * pack_qty
extra           = proposed - requested
total_cents     = boxes * price_cents_box
route           = "DRAFT" if extra == 0 else "PACK_REVIEW"
```

## Dữ liệu danh mục & mã riêng liên quan

- **Mã riêng `V-17`:**
  - `Atelier Nord` (`cust_atelier_nord`) → `CHC-06-020-A2`
  - `Atelier Sud` (`cust_atelier_sud`) → `CHC-06-020-A4`
- **SKU:**
  - `CHC-06-020-A2`: *Vis à tête cylindrique à six pans creux M6 × 20 mm inox A2* · `pack_qty = 100` · `price = 12,00 €` (`1200` cents/hộp)
  - `CHC-06-020-A4`: *Vis à tête cylindrique à six pans creux M6 × 20 mm inox A4* · `pack_qty = 50` · `price = 9,00 €` (`900` cents/hộp)
- **Các chiều dài có sẵn trong danh mục:** `12, 16, 20, 25, 30` mm (không có `22` mm).

---

## 1. DM-001 — Atelier Nord · Lẻ hộp (`PACK_REVIEW`)

- **Câu gốc:** `Bonjour, merci de chiffrer 250 vis réf. V-17.`
- **Khách:** `Atelier Nord` (`cust_atelier_nord`)
- **Trường tách:** `requested = 250`, `client_ref = "V-17"`, các thuộc tính kỹ thuật khác `null`.
- **Tra mã:** `(cust_atelier_nord, "V-17")` → `CHC-06-020-A2`. Không có thuộc tính mâu thuẫn.
- **Tính hộp & tiền:**
  - `boxes = (250 + 100 - 1) // 100 = 3`
  - `proposed = 3 × 100 = 300`
  - `extra = 300 - 250 = 50` (≠ 0)
  - `total_cents = 3 × 1200 = 3600` (**36,00 € HT**)
- **Kết quả:** `PACK_REVIEW` · `WHOLE_BOX_CONFIRMATION_REQUIRED` · `can_export = false`.
- **Câu hỏi tiếng Pháp:** *« Ces vis sont vendues par boîtes de 100. Acceptez-vous 3 boîtes, soit 300 pièces pour 36 € HT ? »*
- **Khi đổi khách sang Atelier Sud:** trở thành `DM-002` (SKU đổi sang `A4`, `DRAFT`, `45,00 € HT`).
- **Khi thêm yêu cầu inox `A4`:** trở thành `DM-003` (`CONFLICT`, trống SKU và giá).

## 2. DM-002 — Atelier Sud · Chẵn hộp (`DRAFT`)

- **Câu gốc:** `Bonjour, merci de chiffrer 250 vis réf. V-17.`
- **Khách:** `Atelier Sud` (`cust_atelier_sud`)
- **Trường tách:** `requested = 250`, `client_ref = "V-17"`.
- **Tra mã:** `(cust_atelier_sud, "V-17")` → `CHC-06-020-A4`.
- **Tính hộp & tiền:**
  - `boxes = (250 + 50 - 1) // 50 = 5`
  - `proposed = 5 × 50 = 250`
  - `extra = 250 - 250 = 0`
  - `total_cents = 5 × 900 = 4500` (**45,00 € HT**)
- **Kết quả:** `DRAFT` · `EXACT_BOX_MATCH` · Chờ nhân viên phê duyệt (`can_export = false` cho tới khi duyệt).
- **Khi đổi khách sang Atelier Nord:** trở thành `DM-001` (`PACK_REVIEW`, `36,00 € HT`).
- **Khi thêm yêu cầu inox `A2`:** mâu thuẫn với `CHC-06-020-A4` → `CONFLICT`.

## 3. DM-003 — Atelier Nord · Mâu thuẫn thông số (`CONFLICT`)

- **Câu gốc:** `Devis pour 250 vis réf. V-17 en inox A4, svp.`
- **Khách:** `Atelier Nord` (`cust_atelier_nord`)
- **Trường tách:** `requested = 250`, `client_ref = "V-17"`, `grade = "A4"`.
- **Tra mã:** `(cust_atelier_nord, "V-17")` → `CHC-06-020-A2` (loại inox `A2`).
- **Kiểm tra mâu thuẫn:** `grade` yêu cầu (`A4`) ≠ `grade` của SKU ánh xạ (`A2`).
- **Kết quả:** `CONFLICT` · `ALIAS_SPEC_CONFLICT` · `sku = null`, `pack_qty = null`, `boxes = null`, `proposed = null`, `extra = null`, `price_cents_box = null`, `total_cents = null` (giữ `requested = 250`).
- **Câu hỏi tiếng Pháp:** *« Votre référence V-17 correspond à l’inox A2, mais votre demande indique A4. Quelle nuance devons-nous retenir ? »*
- **Khi đổi khách sang Atelier Sud (`DM-004`):** `V-17` của Sud là `A4`, khớp `grade = A4` → `DRAFT`, `5` hộp, `250` chiếc, `45,00 € HT`.
- **Khi đổi loại inox thành `A2`:** khớp `CHC-06-020-A2` → `PACK_REVIEW` (300 chiếc, `36,00 € HT`).

## 4. DM-005 — Atelier Nord · Thiếu loại inox (`CLARIFY`)

- **Câu gốc:** `Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?`
- **Khách:** `Atelier Nord` (`cust_atelier_nord`)
- **Trường tách:** `requested = 250`, `client_ref = null`, `head = "CHC"`, `thread_mm = 6`, `length_mm = 20`, `grade = null` (chỉ có từ « inox », **không** mặc định `A2`).
- **Lọc danh mục:** Còn **2** ứng viên: `CHC-06-020-A2` và `CHC-06-020-A4`.
- **Kết quả:** `CLARIFY` · `AMBIGUOUS_CANDIDATES` / `MISSING_GRADE` · `sku = null`, toàn bộ trường hộp & tiền là `null` (giữ `requested = 250`).
- **Câu hỏi tiếng Pháp:** *« Souhaitez-vous de l’inox A2 ou A4 ? »*
- **Khi đổi khách sang Atelier Sud (`DM-006`):** Kết quả giữ nguyên `CLARIFY` vì yêu cầu không dùng mã riêng theo khách.
- **Khi bổ sung inox `A2`:** còn `CHC-06-020-A2` → `PACK_REVIEW` (300 chiếc, `36,00 € HT`).
- **Khi bổ sung inox `A4`:** còn `CHC-06-020-A4` → `DRAFT` (250 chiếc, `45,00 € HT`).

## 5. DM-007 — Atelier Nord · Không có kích thước (`NO_MATCH`)

- **Câu gốc:** `Merci de chiffrer 250 vis CHC M6 × 22 en inox A2.`
- **Khách:** `Atelier Nord` (`cust_atelier_nord`)
- **Trường tách:** `requested = 250`, `client_ref = null`, `head = "CHC"`, `thread_mm = 6`, `length_mm = 22`, `grade = "A2"`.
- **Lọc danh mục:** **0** ứng viên (danh mục chỉ có `20` mm và `25` mm, không có `22` mm). Tuyệt đối **không** tự đổi sang kích thước gần nhất.
- **Kết quả:** `NO_MATCH` · `NO_CATALOG_MATCH` · `sku = null`, toàn bộ trường hộp & tiền là `null` (giữ `requested = 250`).
- **Khi đổi khách sang Atelier Sud (`DM-008`):** Kết quả giữ nguyên `NO_MATCH`.
- **Khi đổi inox sang `A4`:** Vẫn `NO_MATCH` vì không có chiều dài `22` mm.

## 6. DM-009 — Atelier Nord · Đủ thông số theo mô tả (`DRAFT`)

- **Câu gốc:** `Merci de chiffrer 200 vis CHC M6 × 20 en inox A2.`
- **Khách:** `Atelier Nord` (`cust_atelier_nord`)
- **Trường tách:** `requested = 200`, `client_ref = null`, `head = "CHC"`, `thread_mm = 6`, `length_mm = 20`, `grade = "A2"`.
- **Lọc danh mục:** Còn đúng **1** ứng viên: `CHC-06-020-A2` (`pack_qty = 100`, `1200` cents/hộp).
- **Tính hộp & tiền:**
  - `boxes = (200 + 100 - 1) // 100 = 2`
  - `proposed = 2 × 100 = 200`
  - `extra = 0`
  - `total_cents = 2 × 1200 = 2400` (**24,00 € HT**)
- **Kết quả:** `DRAFT` · `EXACT_BOX_MATCH`.
- **Khi đổi khách sang Atelier Sud (`DM-010`):** Kết quả giữ nguyên `DRAFT`, `CHC-06-020-A2`, `24,00 € HT`.
- **Khi đổi inox sang `A4`:** `CHC-06-020-A4` (`pack_qty = 50`, `900` cents/hộp) → `4` hộp, `200` chiếc, `36,00 € HT`, vẫn `DRAFT`.
- **Lưu ý ghép phiếu `Q13` (Tuần 4):** Phiếu Nord gồm `DM-001` (đã xác nhận `300` chiếc = `36 €`) + `DM-009` (`200` chiếc = `24 €`) → **2 dòng riêng**, `5` hộp, `500` chiếc, tổng **`60,00 € HT`**.

---

## Bảng tổng hợp 6 ca

| Ca | Khách | Route | SKU | Requested | Pack | Boxes | Proposed | Extra | Total EUR HT |
|---|---|---|---|---:|---:|---:|---:|---:|---:|
| DM-001 | Atelier Nord | `PACK_REVIEW` | `CHC-06-020-A2` | 250 | 100 | 3 | 300 | +50 | 36,00 |
| DM-002 | Atelier Sud | `DRAFT` | `CHC-06-020-A4` | 250 | 50 | 5 | 250 | 0 | 45,00 |
| DM-003 | Atelier Nord | `CONFLICT` | `—` | 250 | `—` | `—` | `—` | `—` | `—` |
| DM-005 | Atelier Nord | `CLARIFY` | `—` | 250 | `—` | `—` | `—` | `—` | `—` |
| DM-007 | Atelier Nord | `NO_MATCH` | `—` | 250 | `—` | `—` | `—` | `—` | `—` |
| DM-009 | Atelier Nord | `DRAFT` | `CHC-06-020-A2` | 200 | 100 | 2 | 200 | 0 | 24,00 |
