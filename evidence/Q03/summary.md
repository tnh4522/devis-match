# Bằng chứng nghiệm thu Q03 · Quy đổi số lượng và từ chối số lượng không hợp lệ

- **Kết quả:** ĐẠT
- **Thời điểm (UTC):** `2026-12-16T04:23:34.291791+00:00`
- **Git commit:** `c3d456b` (dirty: `False`)
- **Cấu hình:** `baseline_a` (`2.0.0`) · Danh mục: `v1`
- **Endpoint:** `http://localhost:8000`

## Tóm tắt kết quả
- `DM-017` (`4 boîtes de 50`): requested=`200`
- `DM-018` (`2 boîtes de 100`): requested=`200`
- `DM-031` (`1 000 pièces`): requested=`1000`
- Các ca `0` và số âm: `0 vis réf. V-17.` → HTTP `422`, `-50 pièces réf. V-17.` → HTTP `422`, `B-04, quantité 0.` → HTTP `422`

Chi tiết JSON đầy đủ xem tại `result.json`.
