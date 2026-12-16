"""Split DevisMatch-Data-Kit.xlsx into isolated CSV artifacts.

Security / anti-leakage boundary:
- Reads the raw Excel workbook (headers on row 4, i.e. 1-based row index 4).
- Writes runtime catalog inputs under `data/catalog/` (customers, catalog, aliases, manifest).
- Writes RFQ inputs under `data/rfq/` (`rfq_dev.csv`, `rfq_test.csv`).
- Writes reference answers under `evaluation/ground_truth/`
  (`expected_dev.csv`, `expected_test.csv`).
- Never prints test RFQ text or Expected answer rows to stdout.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import unicodedata
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

HEADER_ROW = 4

EXPECTED_CATALOG_HEADERS = [
    "sku",
    "name_fr",
    "head",
    "thread_mm",
    "length_mm",
    "grade",
    "pack_qty",
    "price_eur_box",
]
EXPECTED_ALIASES_HEADERS = ["customer", "client_ref", "sku", "name_fr"]
EXPECTED_RFQ_HEADERS = ["rfq_id", "split", "customer", "request_fr"]
EXPECTED_ANSWER_HEADERS = [
    "rfq_id",
    "split",
    "route",
    "sku",
    "requested",
    "pack_qty",
    "boxes",
    "proposed",
    "total_eur",
    "reason_vi",
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def slugify_customer_id(display_name: str) -> str:
    normalized = unicodedata.normalize("NFKD", display_name.strip())
    ascii_text = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", ascii_text.lower()).strip("_")
    if not slug:
        raise ValueError(f"Cannot derive customer_id from empty name: {display_name!r}")
    return f"cust_{slug}"


def parse_exact_eur(value: Any, *, allow_none: bool = False, field: str = "price") -> str:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        if allow_none:
            return ""
        raise ValueError(f"Missing required monetary value for {field}")
    if isinstance(value, bool):
        raise ValueError(f"Invalid boolean for {field}: {value!r}")

    if isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        # Shortest round-trip decimal removes XML IEEE-754 noise (e.g. 8.800000000000001 -> 8.8)
        # while still exposing true sub-cent inputs like 12.345.
        dec = Decimal(str(value))
    elif isinstance(value, str):
        cleaned = value.strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
        try:
            dec = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal string for {field}: {value!r}") from exc
    else:
        raise ValueError(f"Unsupported type for {field}: {type(value).__name__}")

    if not dec.is_finite():
        raise ValueError(f"Non-finite value for {field}: {value!r}")
    if dec < 0:
        raise ValueError(f"Negative monetary value for {field}: {value!r}")

    cents = dec * Decimal(100)
    if cents != cents.to_integral_value():
        raise ValueError(f"Value for {field} cannot be represented in exact cents: {value!r}")
    return f"{dec:.2f}"


def parse_int_str(value: Any, *, allow_none: bool = False, field: str = "value") -> str:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        if allow_none:
            return ""
        raise ValueError(f"Missing required integer for {field}")
    if isinstance(value, bool):
        raise ValueError(f"Invalid boolean for {field}: {value!r}")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        raise ValueError(f"Non-integer float for {field}: {value!r}")
    if isinstance(value, str):
        return str(int(value.strip()))
    raise ValueError(f"Unsupported type for {field}: {type(value).__name__}")


def clean_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def read_table(ws: Any, expected_headers: list[str], sheet_name: str) -> list[dict[str, Any]]:
    width = len(expected_headers)
    header_cells = [clean_str(ws.cell(row=HEADER_ROW, column=i + 1).value) for i in range(width)]
    if header_cells != expected_headers:
        raise ValueError(
            f"Sheet {sheet_name!r} row {HEADER_ROW} headers mismatch: "
            f"got {header_cells}, expected {expected_headers}"
        )

    rows: list[dict[str, Any]] = []
    for r_idx in range(HEADER_ROW + 1, ws.max_row + 1):
        raw_vals = [ws.cell(row=r_idx, column=i + 1).value for i in range(width)]
        if all(v is None or (isinstance(v, str) and v.strip() == "") for v in raw_vals):
            continue
        rows.append(dict(zip(expected_headers, raw_vals, strict=True)))
    return rows


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def prepare_data(source_xlsx: Path, repo_root: Path) -> dict[str, Any]:
    if not source_xlsx.exists():
        raise FileNotFoundError(f"Source workbook not found: {source_xlsx}")

    wb = load_workbook(source_xlsx, read_only=False, data_only=True)
    try:
        catalog_raw = read_table(wb["Catalog"], EXPECTED_CATALOG_HEADERS, "Catalog")
        aliases_raw = read_table(wb["Aliases"], EXPECTED_ALIASES_HEADERS, "Aliases")
        rfq_raw = read_table(wb["RFQ"], EXPECTED_RFQ_HEADERS, "RFQ")
        expected_raw = read_table(wb["Expected"], EXPECTED_ANSWER_HEADERS, "Expected")
    finally:
        wb.close()

    # 1. Catalog
    catalog_rows: list[dict[str, str]] = []
    for row in catalog_raw:
        catalog_rows.append(
            {
                "sku": clean_str(row["sku"]),
                "name_fr": clean_str(row["name_fr"]),
                "head": clean_str(row["head"]).upper(),
                "thread_mm": parse_int_str(row["thread_mm"], field="thread_mm"),
                "length_mm": parse_int_str(row["length_mm"], field="length_mm"),
                "grade": clean_str(row["grade"]).upper(),
                "pack_qty": parse_int_str(row["pack_qty"], field="pack_qty"),
                "price_eur_box": parse_exact_eur(row["price_eur_box"], field="price_eur_box"),
            }
        )

    # 2. Customers (derived deterministically from Aliases and verified against RFQ)
    customer_names = sorted({clean_str(r["customer"]) for r in aliases_raw})
    customer_map: dict[str, str] = {}
    customers_rows: list[dict[str, str]] = []
    for name in customer_names:
        cid = slugify_customer_id(name)
        if cid in customer_map.values():
            raise ValueError(f"Customer ID collision for {name!r}: {cid}")
        customer_map[name] = cid
        customers_rows.append({"customer_id": cid, "display_name": name})

    # 3. Aliases (include stable customer_id; drop redundant name_fr)
    aliases_rows: list[dict[str, str]] = []
    for row in aliases_raw:
        cname = clean_str(row["customer"])
        aliases_rows.append(
            {
                "customer_id": customer_map[cname],
                "customer": cname,
                "client_ref": clean_str(row["client_ref"]),
                "sku": clean_str(row["sku"]),
            }
        )

    # 4. RFQ (split into dev and test; preserve original request_fr verbatim)
    rfq_dev: list[dict[str, str]] = []
    rfq_test: list[dict[str, str]] = []
    seen_rfq_ids: set[str] = set()
    for row in rfq_raw:
        rfq_id = clean_str(row["rfq_id"])
        if rfq_id in seen_rfq_ids:
            raise ValueError(f"Duplicate rfq_id: {rfq_id}")
        seen_rfq_ids.add(rfq_id)
        split = clean_str(row["split"]).lower()
        cname = clean_str(row["customer"])
        if cname not in customer_map:
            raise ValueError(f"Unknown customer {cname!r} in RFQ {rfq_id}")
        request_fr = "" if row["request_fr"] is None else str(row["request_fr"]).strip()
        out_row = {
            "rfq_id": rfq_id,
            "split": split,
            "customer_id": customer_map[cname],
            "customer": cname,
            "request_fr": request_fr,
        }
        if split == "dev":
            rfq_dev.append(out_row)
        elif split == "test":
            rfq_test.append(out_row)
        else:
            raise ValueError(f"Unexpected split {split!r} in RFQ {rfq_id}")

    # 5. Expected (split into dev and test under evaluation/ground_truth/)
    exp_dev: list[dict[str, str]] = []
    exp_test: list[dict[str, str]] = []
    seen_exp_ids: set[str] = set()
    for row in expected_raw:
        rfq_id = clean_str(row["rfq_id"])
        if rfq_id in seen_exp_ids:
            raise ValueError(f"Duplicate rfq_id in Expected: {rfq_id}")
        seen_exp_ids.add(rfq_id)
        split = clean_str(row["split"]).lower()
        out_row = {
            "rfq_id": rfq_id,
            "split": split,
            "route": clean_str(row["route"]).upper(),
            "sku": clean_str(row["sku"]),
            "requested": parse_int_str(row["requested"], allow_none=True, field="requested"),
            "pack_qty": parse_int_str(row["pack_qty"], allow_none=True, field="pack_qty"),
            "boxes": parse_int_str(row["boxes"], allow_none=True, field="boxes"),
            "proposed": parse_int_str(row["proposed"], allow_none=True, field="proposed"),
            "total_eur": parse_exact_eur(row["total_eur"], allow_none=True, field="total_eur"),
            "reason_vi": clean_str(row["reason_vi"]),
        }
        if split == "dev":
            exp_dev.append(out_row)
        elif split == "test":
            exp_test.append(out_row)
        else:
            raise ValueError(f"Unexpected split {split!r} in Expected {rfq_id}")

    if seen_rfq_ids != seen_exp_ids:
        raise ValueError("RFQ IDs and Expected IDs do not match.")

    catalog_dir = repo_root / "data" / "catalog"
    rfq_dir = repo_root / "data" / "rfq"
    gt_dir = repo_root / "evaluation" / "ground_truth"

    customers_path = catalog_dir / "customers.csv"
    catalog_path = catalog_dir / "catalog.csv"
    aliases_path = catalog_dir / "aliases.csv"
    rfq_dev_path = rfq_dir / "rfq_dev.csv"
    rfq_test_path = rfq_dir / "rfq_test.csv"
    exp_dev_path = gt_dir / "expected_dev.csv"
    exp_test_path = gt_dir / "expected_test.csv"

    write_csv(customers_path, ["customer_id", "display_name"], customers_rows)
    write_csv(catalog_path, EXPECTED_CATALOG_HEADERS, catalog_rows)
    write_csv(aliases_path, ["customer_id", "customer", "client_ref", "sku"], aliases_rows)
    write_csv(
        rfq_dev_path, ["rfq_id", "split", "customer_id", "customer", "request_fr"], rfq_dev
    )
    write_csv(
        rfq_test_path, ["rfq_id", "split", "customer_id", "customer", "request_fr"], rfq_test
    )
    write_csv(exp_dev_path, EXPECTED_ANSWER_HEADERS, exp_dev)
    write_csv(exp_test_path, EXPECTED_ANSWER_HEADERS, exp_test)

    # Manifest inside data/catalog contains only catalog inputs (never ground truth).
    catalog_manifest = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "source_workbook": source_xlsx.name,
        "source_workbook_sha256": sha256_file(source_xlsx),
        "files": {
            "customers.csv": {
                "rows": len(customers_rows),
                "sha256": sha256_file(customers_path),
            },
            "catalog.csv": {
                "rows": len(catalog_rows),
                "sha256": sha256_file(catalog_path),
            },
            "aliases.csv": {
                "rows": len(aliases_rows),
                "sha256": sha256_file(aliases_path),
            },
        },
    }
    manifest_path = catalog_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(catalog_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    return {
        "source_sha256": catalog_manifest["source_workbook_sha256"],
        "counts": {
            "customers": len(customers_rows),
            "catalog_skus": len(catalog_rows),
            "aliases": len(aliases_rows),
            "rfq_dev": len(rfq_dev),
            "rfq_test": len(rfq_test),
            "expected_dev": len(exp_dev),
            "expected_test": len(exp_test),
        },
        "catalog_files_sha256": {
            k: v["sha256"] for k, v in catalog_manifest["files"].items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Split DevisMatch-Data-Kit.xlsx into CSV files.")
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("data-prep/DevisMatch-Data-Kit.xlsx"),
        help="Path to DevisMatch-Data-Kit.xlsx",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path("."),
        help="Repository root directory",
    )
    args = parser.parse_args()
    summary = prepare_data(args.source.resolve(), args.repo_root.resolve())
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
