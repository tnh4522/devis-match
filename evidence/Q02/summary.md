# Bằng chứng nghiệm thu Q02 · Mã riêng theo khách và tính hộp nguyên (V-17)

- **Kết quả:** ĐẠT (trên DB đã chạy)
- **Thời điểm (UTC):** `2026-12-16T04:05:44.473299+00:00`
- **Git commit:** `462c2b1` (dirty: `False`)
- **Python:** `3.14.5`
- **Cơ sở dữ liệu đã chạy:** PostgreSQL (`PostgreSQL 16.16 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit`)
- **Chế độ tích hợp:** `ERP_MODE=mock`, `AI_MODE=off`
- **Health check (`/health`):** HTTP `200`

## Tóm tắt kết quả
- **DM-001 (Atelier Nord, 250 × V-17):** `PACK_REVIEW` · `CHC-06-020-A2` · 3 hộp (300 chiếc, +50) · `3600` cents (`36,00 € HT`) · `can_export=False`
- **DM-002 (Atelier Sud, 250 × V-17):** `DRAFT` · `CHC-06-020-A4` · 5 hộp (250 chiếc, +0) · `4500` cents (`45,00 € HT`) · `can_export=False`
- **DM-003 (Atelier Nord, 250 × V-17 inox A4):** `CONFLICT` · sku=`None` · total_cents=`None`
- Chuỗi đổi khách liên tiếp Nord → Sud → Nord: CHC-06-020-A2 → CHC-06-020-A4 → CHC-06-020-A2

Chi tiết JSON đầy đủ xem tại `result.json`.
