# Bằng chứng nghiệm thu Q08 · Ràng buộc thông số khi xếp hạng (adversarial scoring)

- **Kết quả:** ĐẠT
- **Thời điểm (UTC):** `2026-12-16T04:49:44.524638+00:00`
- **Git commit:** `34c4de3` (dirty: `False`)
- **Cơ sở dữ liệu:** `postgresql`

## Tóm tắt kết quả
- Gán điểm `100.0` cho `A4` khi yêu cầu `A2`: `DRAFT` · `CHC-06-020-A2` (không lọt `A4`).
- Gán điểm `100.0` cho `20 mm` khi yêu cầu `22 mm`: `NO_MATCH` · sku=`None` · lưu `3` ứng viên bị loại kèm lý do `length_mm`.
- Thiếu inox nhưng `A4` đạt `100.0`: vẫn `CLARIFY`, không tự nâng thành `DRAFT`.

Chi tiết JSON đầy đủ xem tại `result.json`.
