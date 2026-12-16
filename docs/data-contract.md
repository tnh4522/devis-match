# Hợp đồng dữ liệu (Data Contract)

Tài liệu này mô tả nguồn dữ liệu, ranh giới cách ly đáp án, định dạng tệp CSV đã tách và lược đồ cơ sở dữ liệu PostgreSQL của DevisMatch (Tuần 1: các bảng nền tảng danh mục).

## 1. Ranh giới cách ly dữ liệu

```text
data-prep/DevisMatch-Data-Kit.xlsx   (chỉ script chuẩn bị dữ liệu đọc, không mount vào API)
        │
        ▼  scripts/prepare_data.py
├── data/catalog/                    (MOUNT :ro vào API / bộ nạp)
│   ├── customers.csv                (2 khách hàng, ID ổn định)
│   ├── catalog.csv                  (120 SKU, đơn giá 2 chữ số thập phân EUR)
│   ├── aliases.csv                  (12 ánh xạ mã riêng theo khách)
│   └── manifest.json                (SHA-256 & số dòng của riêng 3 tệp trên)
├── data/rfq/                        (chỉ bộ chạy thí nghiệm đọc)
│   ├── rfq_dev.csv                  (40 dòng DM-001..DM-040)
│   └── rfq_test.csv                 (20 dòng DM-041..DM-060 — khóa cho tới S32)
└── evaluation/ground_truth/         (CHỈ bộ chấm độc lập đọc, không mount vào API)
    ├── expected_dev.csv             (40 dòng đáp án dev)
    └── expected_test.csv            (20 dòng đáp án test — blind holdout)
```

- `backend/app/` **không bao giờ** đọc `DevisMatch-Data-Kit.xlsx`, `evaluation/ground_truth/`, hay `Expected`.
- `docker-compose.yml` chỉ mount `./data/catalog:/data/catalog:ro`.
- `backend/tests/test_isolation.py` kiểm tra tĩnh rằng mã nguồn runtime không tham chiếu `Expected` hay workbook gốc.

## 2. Định dạng các tệp CSV đầu vào cho bộ nạp (`data/catalog/`)

Mọi tệp dùng mã hóa `UTF-8` (không BOM), kết thúc dòng `LF`, dấu phân cách `,`.

### `customers.csv`
| Cột | Kiểu | Bắt buộc | Quy tắc |
|---|---|---|---|
| `customer_id` | string | Có | Khóa ổn định dạng `cust_<slug>`, duy nhất, không dùng tên hiển thị làm khóa ngoại. |
| `display_name` | string | Có | Tên hiển thị duy nhất (VD: `Atelier Nord`). |

### `catalog.csv`
| Cột | Kiểu | Bắt buộc | Quy tắc |
|---|---|---|---|
| `sku` | string | Có | Duy nhất trong phiên bản danh mục. |
| `name_fr` | string | Có | Không rỗng. |
| `head` | enum | Có | Một trong `CHC`, `TH`, `FHC`. |
| `thread_mm` | int | Có | `> 0`. |
| `length_mm` | int | Có | `> 0`. |
| `grade` | enum | Có | Một trong `A2`, `A4`. |
| `pack_qty` | int | Có | `> 0` (số chiếc/hộp nguyên). |
| `price_eur_box` | decimal string | Có | `> 0`, biểu diễn được chính xác đến **1 cent** (tối đa 2 chữ số thập phân, VD `8.80`, `12.00`). Giá trị như `12.345`, `0`, `-5` hoặc rỗng làm hỏng cả lô. |

- Ràng buộc cấu hình duy nhất: không được tồn tại hai SKU có cùng `(head, thread_mm, length_mm, grade)` trong cùng một phiên bản danh mục.
- Xử lý sai số Excel XML: trong `DevisMatch-Data-Kit.xlsx`, 13 ô số thực mang đuôi IEEE-754 (VD `8.800000000000001`). `scripts/prepare_data.py` dùng `Decimal(str(float_value))` (biểu diễn thập phân ngắn nhất) rồi kiểm tra chia hết cho `0.01`, nên làm sạch nhiễu nhị phân mà vẫn từ chối các giá trị thực sự lẻ dưới 1 cent như `12.345`.

### `aliases.csv`
| Cột | Kiểu | Bắt buộc | Quy tắc |
|---|---|---|---|
| `customer_id` | string | Có | Phải tồn tại trong `customers.csv` (hoặc bảng `customers`). |
| `customer` | string | Có | Phải khớp `display_name` tương ứng của `customer_id`. |
| `client_ref` | string | Có | Lưu nguyên văn vào `raw_ref`. |
| `sku` | string | Có | Phải tồn tại trong `catalog.csv` của **cùng phiên bản**. |

- Chuẩn hóa `normalized_ref`: chuẩn hóa Unicode `NFKC` + bỏ dấu, cắt khoảng trắng, chuyển chữ hoa, loại bỏ khoảng trắng và các dấu gạch (`-`, `–`, `—`, `−`, `_`). Ví dụ: `V-17`, `v 17`, `V17` → `V17`.
- Duy nhất theo `(catalog_version_id, customer_id, normalized_ref)`. Hai khách **khác nhau** được phép dùng cùng `normalized_ref` trỏ tới hai SKU khác nhau.

## 3. Tính `source_hash` và tính lũy đẳng (Idempotency)

Bộ nạp (`python -m app.catalog.ingest`) tính `source_hash` = SHA-256 trên nội dung chuẩn hóa (`customers.csv`, `catalog.csv`, `aliases.csv` theo thứ tự khóa) của lô nạp:
- Nếu `source_hash` trùng với phiên bản đang `is_active = true`: trả `SKIPPED_NOOP`, **không** tăng số bản ghi trong `catalog_versions`, `customers`, `products`, `customer_aliases`.
- Nếu `source_hash` trùng với một phiên bản cũ đang không kích hoạt: chuyển `is_active` về phiên bản đó trong một giao dịch, trả `REACTIVATED`, không nhân bản dữ liệu.
- Nếu `source_hash` mới: trong **một giao dịch duy nhất**, upsert khách hàng mới, tạo `catalog_versions` (`is_active = false`), chèn toàn bộ `products`, chèn toàn bộ `customer_aliases`, sau đó deactivate bản cũ và kích hoạt bản mới (`is_active = true`).
- Nếu bất kỳ bước nào lỗi (thiếu cột, sai kiểu, giá lẻ dưới 1 cent, trùng SKU, trùng cấu hình, trùng `(customer, normalized_ref)`, SKU không tồn tại, vi phạm ràng buộc DB): **rollback toàn bộ giao dịch**, giữ nguyên 100% dữ liệu cũ và phiên bản active cũ.
- Bảng `catalog_import_runs` là nhật ký kiểm toán chỉ thêm (append-only), ghi lại mọi lần nạp (`SUCCEEDED`, `SKIPPED_NOOP`, `REACTIVATED`, `FAILED`) trong giao dịch riêng sau khi lô chính kết thúc hoặc rollback.

## 4. Lược đồ cơ sở dữ liệu (Migration `0001_initial_catalog_schema`)

### Đã triển khai trong Tuần 1
| Bảng | Khóa chính | Ràng buộc chính |
|---|---|---|
| `catalog_versions` | `id` (int) | `UNIQUE(version_code)`, `UNIQUE(source_hash)`, partial unique index đảm bảo tối đa 1 dòng `is_active = true`. |
| `catalog_import_runs` | `id` (int) | `CHECK(status IN ('SUCCEEDED','SKIPPED_NOOP','REACTIVATED','FAILED'))`, FK `catalog_version_id` (nullable). |
| `customers` | `id` (string) | `UNIQUE(display_name)`. |
| `products` | `id` (int) | `UNIQUE(catalog_version_id, sku)`, `UNIQUE(catalog_version_id, head, thread_mm, length_mm, grade)`, `CHECK` miền giá trị `head`, `grade`, `currency='EUR'`, số dương cho `thread_mm`, `length_mm`, `pack_qty`, `price_cents_box`. |
| `customer_aliases` | `id` (int) | `UNIQUE(catalog_version_id, customer_id, normalized_ref)`, FK ghép `(catalog_version_id, sku) -> products(catalog_version_id, sku)`, FK `customer_id -> customers(id)`. |

### Đã bổ sung trong Tuần 2 (`0002_rfq_and_match_tables`)
| Bảng | Khóa chính | Ràng buộc chính |
|---|---|---|
| `rfqs` | `id` (int) | FK `customer_id`, FK `catalog_version_id`, `CHECK(source IN ('text','xlsx','api'))`, `CHECK(version >= 1)`. |
| `rfq_lines` | `id` (int) | FK `rfq_id` (`CASCADE`), `UNIQUE(rfq_id, line_no)`, `CHECK(line_no >= 1)`. |
| `match_runs` | `id` (int) | FK `rfq_id` (`CASCADE`), FK `catalog_version_id`, `config_name`, `config_version`, `is_initial` (lưu riêng lần chạy đầu). |
| `line_decisions` | `id` (int) | FK `match_run_id` (`CASCADE`), FK `rfq_line_id` (`CASCADE`), `UNIQUE(match_run_id, rfq_line_id)`, `CHECK(route IN (...))`, lưu `evidence_json`, `candidates_json`, `conflicts_json`, `missing_fields_json` (`JSONB` trên PostgreSQL). |

### Đã bổ sung trong Tuần 3 (`0003_ai_telemetry_and_ranking`)
- **`match_runs`:** thêm `ai_mode`, `model_name`, `prompt_version`, `ai_calls_count`, `ai_real_calls_count`, `ai_errors_count`, `ai_input_tokens`, `ai_output_tokens`, `ai_total_tokens`, `ai_estimated_cost_usd`.
- **`line_decisions`:** thêm `rejected_candidates_json`, `ai_suggestions_json`, `ai_trace_json` (`JSONB` trên PostgreSQL).

### Dự kiến bổ sung ở các tuần sau (theo mục 4.3 kế hoạch)
- **Tuần 4:** `review_events`, `quotes`, `quote_lines`.
- **Tuần 5:** `erp_exports`.

## 5. Khác biệt PostgreSQL vs SQLite trong kiểm thử cục bộ

- **Môi trường chính (Docker Compose & CI):** PostgreSQL 16 (`psycopg` v3).
- **Kiểm thử cục bộ khi không bật Docker:** SQLite tự động bật `PRAGMA foreign_keys=ON` trên mọi kết nối để thực thi cả khóa ngoại ghép, `UNIQUE`, `CHECK` và partial unique index (`sqlite_where`). Mọi bằng chứng nghiệm thu môi trường sạch đều phải ghi rõ loại DB đã chạy.
