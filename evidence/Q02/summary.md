# Bằng chứng nghiệm thu Q02 · Mã riêng theo khách và tính hộp nguyên (V-17)

- **Kết quả:** ĐẠT (trên DB đã chạy) — CHỜ XÁC MINH POSTGRESQL
- **Thời điểm (UTC):** `2026-12-16T04:03:42.767123+00:00`
- **Git commit:** `270bc5f` (dirty: `True`)
- **Python:** `3.14.5`
- **Cơ sở dữ liệu đã chạy:** SQLite (`3.50.4`, `PRAGMA foreign_keys=ON`) — cần chạy lại với PostgreSQL khi bật Docker Desktop để chốt môi trường đích.
- **Chế độ tích hợp:** `ERP_MODE=mock`, `AI_MODE=off`
- **Health check (`/health`):** HTTP `200`

## Tóm tắt kết quả
- **DM-001 (Atelier Nord, 250 × V-17):** `PACK_REVIEW` · `CHC-06-020-A2` · 3 hộp (300 chiếc, +50) · `3600` cents (`36,00 € HT`) · `can_export=False`
- **DM-002 (Atelier Sud, 250 × V-17):** `DRAFT` · `CHC-06-020-A4` · 5 hộp (250 chiếc, +0) · `4500` cents (`45,00 € HT`) · `can_export=False`
- **DM-003 (Atelier Nord, 250 × V-17 inox A4):** `CONFLICT` · sku=`None` · total_cents=`None`
- Chuỗi đổi khách liên tiếp Nord → Sud → Nord: CHC-06-020-A2 → CHC-06-020-A4 → CHC-06-020-A2

Chi tiết JSON đầy đủ xem tại `result.json`.
