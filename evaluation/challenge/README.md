# Tập 12 câu thử thách riêng (S13)

Tập này gồm 12 yêu cầu giả lập (`CH-001`..`CH-012`), chia đều 4 nhóm (3 câu/nhóm), được **gắn nhãn trước khi chạy thí nghiệm** và tách biệt hoàn toàn khỏi `dev` (`DM-001`..`DM-040`) lẫn `test` (`DM-041`..`DM-060`).

- **Mục đích:** Tìm lỗi trích xuất, kiểm tra hồi quy, kiểm chứng xếp hạng RapidFuzz và kiểm chứng cơ chế xác minh nguồn + chống prompt injection của AI.
- **Không dùng để thay thế `dev` khi chọn cấu hình:** Quyết định chọn bản A/B/C vẫn dựa trên điểm của 40 câu `dev` theo mục 6.2 kế hoạch.

## Các cặp tối thiểu (khác đúng 1 yếu tố)
- `CH-001` vs `CH-003`: lỗi gõ `cylindriqe` → `CLARIFY` vs viết đúng đảo thứ tự từ `tête six pans creux cylindrique` → `DRAFT` (khi có xác minh AI).
- `CH-004` vs `CH-005`: chiều dài `20 mm` (`DRAFT`) vs `21 mm` (`NO_MATCH`).
- `CH-004` vs `CH-007`: số lượng `200` (`DRAFT`, 2 hộp) vs `201` (`PACK_REVIEW`, 3 hộp, +99 chiếc).
- `CH-010` vs `CH-011`: đối xứng khách hàng & inox (`Nord` V-17 + A4 vs `Sud` V-17 + A2, đều `CONFLICT`).
