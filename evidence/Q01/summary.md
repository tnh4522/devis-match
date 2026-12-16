# Bằng chứng nghiệm thu Q01 · Tính toàn vẹn dữ liệu, nạp lặp và rollback

- **Kết quả:** ĐẠT (trên DB đã chạy) — CHỜ XÁC MINH POSTGRESQL
- **Thời điểm (UTC):** `2026-12-16T04:03:42.767123+00:00`
- **Git commit:** `270bc5f` (dirty: `True`)
- **Python:** `3.14.5`
- **Cơ sở dữ liệu đã chạy:** SQLite (`3.50.4`, `PRAGMA foreign_keys=ON`) — cần chạy lại với PostgreSQL khi bật Docker Desktop để chốt môi trường đích.
- **Chế độ tích hợp:** `ERP_MODE=mock`, `AI_MODE=off`
- **Health check (`/health`):** HTTP `200`

## Tóm tắt kết quả
- Lần nạp 1: `SUCCEEDED` (`v1`) → `{'catalog_versions': 1, 'customers': 2, 'products': 120, 'customer_aliases': 12}`
- Lần nạp 2 (cùng dữ liệu): `SKIPPED_NOOP` → `{'catalog_versions': 1, 'customers': 2, 'products': 120, 'customer_aliases': 12}`
- Tiêm lỗi (đều bị từ chối & giữ nguyên số dòng):
  - `duplicate_sku`: rejected=`True`, counts_after=`{'catalog_versions': 1, 'customers': 2, 'products': 120, 'customer_aliases': 12}`
  - `alias_missing_sku`: rejected=`True`, counts_after=`{'catalog_versions': 1, 'customers': 2, 'products': 120, 'customer_aliases': 12}`
  - `db_fk_rollback`: rejected=`True`, counts_after=`{'catalog_versions': 1, 'customers': 2, 'products': 120, 'customer_aliases': 12}`

Chi tiết JSON đầy đủ xem tại `result.json`.
