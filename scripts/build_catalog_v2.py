"""Generate optional expanded Catalog v2 (378 SKUs, 4 customers, 24 overlapping aliases).

Keeps `data/catalog/` (catalog v1, 120 SKUs) untouched so all v1.0 & legacy_v1
benchmarks remain bit-for-bit reproducible, while letting DevisMatch showcase
versioned catalog scaling (`catalog_versions`) and harder candidate ranking.
"""

from __future__ import annotations

import csv
import hashlib
import json
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

HEADS = {
    "CHC": ("Vis à tête cylindrique à six pans creux", Decimal("1.00")),
    "TH": ("Vis à tête hexagonale", Decimal("0.92")),
    "FHC": ("Vis à tête fraisée à six pans creux", Decimal("1.06")),
}
THREADS = (3, 4, 5, 6, 8, 10, 12)
LENGTHS = (10, 12, 16, 20, 25, 30, 40, 50, 60)
GRADES = {
    "A2": (100, Decimal("1.00")),
    "A4": (50, Decimal("0.75")),  # half-box pack at 1.5x per-piece price
}

CUSTOMERS = [
    ("cust_atelier_nord", "Atelier Nord"),
    ("cust_atelier_sud", "Atelier Sud"),
    ("cust_meca_lyon", "Méca Lyon Industrie"),
    ("cust_marine_brest", "Chantier Marine Brest"),
]

ALIAS_CODES = ("V-17", "B-04", "K-12", "D-21", "R-08", "S-34")
ALIAS_MAP = {
    "cust_atelier_nord": [
        "CHC-06-020-A2",
        "TH-08-025-A4",
        "FHC-05-016-A2",
        "CHC-04-012-A4",
        "TH-06-030-A2",
        "FHC-08-025-A2",
    ],
    "cust_atelier_sud": [
        "CHC-06-020-A4",
        "TH-08-030-A4",
        "CHC-05-016-A2",
        "FHC-04-012-A4",
        "TH-05-020-A4",
        "FHC-08-025-A4",
    ],
    "cust_meca_lyon": [
        "CHC-10-040-A2",
        "TH-12-050-A2",
        "FHC-06-020-A2",
        "CHC-03-010-A2",
        "TH-10-030-A2",
        "FHC-10-040-A2",
    ],
    "cust_marine_brest": [
        "CHC-10-040-A4",
        "TH-12-060-A4",
        "FHC-06-020-A4",
        "CHC-03-010-A4",
        "TH-10-040-A4",
        "FHC-12-050-A4",
    ],
}


def build_catalog_v2(out_dir: Path) -> dict[str, object]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cust_path = out_dir / "customers.csv"
    with cust_path.open("w", encoding="utf-8", newline="") as handle:
        w = csv.writer(handle)
        w.writerow(["customer_id", "customer"])
        w.writerows(CUSTOMERS)

    cat_path = out_dir / "catalog.csv"
    skus: set[str] = set()
    with cat_path.open("w", encoding="utf-8", newline="") as handle:
        w = csv.writer(handle)
        w.writerow(
            [
                "sku",
                "name_fr",
                "head",
                "thread_mm",
                "length_mm",
                "grade",
                "pack_qty",
                "price_eur_box",
            ]
        )
        for head, (label_fr, h_mult) in HEADS.items():
            for th in THREADS:
                for lg in LENGTHS:
                    for grade, (pack_qty, g_mult) in GRADES.items():
                        sku = f"{head}-{th:02d}-{lg:03d}-{grade}"
                        skus.add(sku)
                        base = (
                            Decimal("4.00")
                            + Decimal(th) * Decimal("0.95")
                            + Decimal(lg) * Decimal("0.18")
                        )
                        price = (base * h_mult * g_mult).quantize(Decimal("0.01"))
                        name_fr = f"{label_fr} M{th} × {lg} mm inox {grade}"
                        w.writerow([sku, name_fr, head, th, lg, grade, pack_qty, f"{price:.2f}"])

    alias_path = out_dir / "aliases.csv"
    name_by_id = dict(CUSTOMERS)
    with alias_path.open("w", encoding="utf-8", newline="") as handle:
        w = csv.writer(handle)
        w.writerow(["customer_id", "customer", "client_ref", "sku"])
        for cid, mapped in ALIAS_MAP.items():
            for code, sku in zip(ALIAS_CODES, mapped, strict=True):
                assert sku in skus, f"Missing SKU {sku}"
                w.writerow([cid, name_by_id[cid], code, sku])

    manifest = {
        "version_hint": "v2",
        "customers_count": len(CUSTOMERS),
        "products_count": len(skus),
        "aliases_count": sum(len(v) for v in ALIAS_MAP.values()),
        "files": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (cust_path, cat_path, alias_path)
        },
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    print(json.dumps(build_catalog_v2(REPO_ROOT / "data/catalog_v2"), indent=2))
