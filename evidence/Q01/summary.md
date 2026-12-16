# Bằng chứng nghiệm thu Q01 · Tính toàn vẹn dữ liệu, nạp lặp và rollback

- **Kết quả:** ĐẠT (trên DB đã chạy)
- **Thời điểm (UTC):** `2026-12-16T04:05:44.473299+00:00`
- **Git commit:** `462c2b1` (dirty: `False`)
- **Python:** `3.14.5`
- **Cơ sở dữ liệu đã chạy:** PostgreSQL (`PostgreSQL 16.16 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit`)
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
