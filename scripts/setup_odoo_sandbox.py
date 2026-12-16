"""Bootstrap the optional local Odoo 19 Community Docker sandbox for S31/Q18.

Idempotently seeds EUR currency, Units of Measure (`Box of 50`, `Box of 100`),
the two synthetic customers (`ERP-PARTNER-NORD`, `ERP-PARTNER-SUD`), and the
120 synthetic catalog SKUs from `data/catalog/catalog.csv`. Writes `ODOO_URL`,
`ODOO_DB`, and a newly generated Bearer `ODOO_API_KEY` to gitignored `.env.odoo`
without printing the secret key to stdout.

Usage:
    python scripts/setup_odoo_sandbox.py
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG_CSV = REPO_ROOT / "data" / "catalog" / "catalog.csv"

ODOO_SHELL_SCRIPT = r"""
import json, os, sys

payload = json.loads(os.environ["DEVISMATCH_ODOO_SEED"])
db_name = env.cr.dbname

eur = env["res.currency"].with_context(active_test=False).search([("name", "=", "EUR")], limit=1)
if not eur:
    raise RuntimeError("EUR currency not found in Odoo database.")
if not eur.active:
    eur.write({"active": True})

company = env.ref("base.main_company")
if company.currency_id.id != eur.id:
    try:
        company.write({"currency_id": eur.id})
    except Exception:
        # Fallback if journal items already exist on an existing sandbox.
        pass

if "product.pricelist" in env:
    eur_pl = env["product.pricelist"].search([("currency_id", "=", eur.id)], limit=1)
    if not eur_pl:
        eur_pl = env["product.pricelist"].create({"name": "DevisMatch EUR", "currency_id": eur.id})
else:
    eur_pl = None

# Enable Units of Measure feature group if available.
group_uom = env.ref("uom.group_uom", raise_if_not_found=False)
group_user = env.ref("base.group_user", raise_if_not_found=False)
if group_uom and group_user and group_uom not in group_user.implied_ids:
    group_user.write({"implied_ids": [(4, group_uom.id)]})

units_uom = env.ref("uom.product_uom_unit", raise_if_not_found=False)
if not units_uom:
    units_uom = env["uom.uom"].search([("name", "=", "Units")], limit=1)
if not units_uom:
    raise RuntimeError("Base 'Units' UoM not found.")

box_uoms = {}
for qty in sorted({int(p["pack_qty"]) for p in payload["products"]}):
    name = f"Box of {qty}"
    uom = env["uom.uom"].search([("name", "=", name)], limit=1)
    if not uom:
        uom = env["uom.uom"].create({
            "name": name,
            "relative_uom_id": units_uom.id,
            "relative_factor": float(qty),
            "rounding": 1.0,
        })
    box_uoms[qty] = uom

partners_created = 0
for partner in payload["partners"]:
    existing = env["res.partner"].search([("ref", "=", partner["ref"])], limit=1)
    vals = {"name": partner["name"], "ref": partner["ref"], "is_company": True}
    if eur_pl and "property_product_pricelist" in env["res.partner"]._fields:
        vals["property_product_pricelist"] = eur_pl.id
    if existing:
        existing.write(vals)
    else:
        env["res.partner"].create(vals)
        partners_created += 1

products_created = 0
for prod in payload["products"]:
    sku = prod["sku"]
    qty = int(prod["pack_qty"])
    price = float(prod["price_eur_box"])
    existing = env["product.product"].with_context(active_test=False).search(
        [("default_code", "=", sku)], limit=1
    )
    vals = {
        "name": prod["name_fr"],
        "default_code": sku,
        "type": "consu",
        "sale_ok": True,
        "active": True,
        "list_price": price,
        "uom_id": box_uoms[qty].id,
        "taxes_id": [(5, 0, 0)],
    }
    if existing:
        existing.write(vals)
    else:
        env["product.product"].create(vals)
        products_created += 1

admin = env.ref("base.user_admin")
apikeys = env["res.users.apikeys"].with_user(admin)
old_keys = apikeys.search([("name", "=", "devismatch-sandbox"), ("user_id", "=", admin.id)])
if old_keys:
    old_keys.unlink()
raw_key = apikeys._generate(None, "devismatch-sandbox", None)
env.cr.commit()

print("__SEED_RESULT__" + json.dumps({
    "db": db_name,
    "company_currency": company.currency_id.name,
    "eur_pricelist": eur_pl.name if eur_pl else None,
    "box_uoms": {
        str(k): {"id": v.id, "name": v.name, "factor": v.factor}
        for k, v in box_uoms.items()
    },
    "partners_total": len(payload["partners"]),
    "partners_created": partners_created,
    "products_total": len(payload["products"]),
    "products_created": products_created,
    "api_key": raw_key,
}))
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap local Odoo 19 Docker sandbox.")
    parser.add_argument("--db", default="odoo_sandbox")
    parser.add_argument("--url", default="http://localhost:8069")
    parser.add_argument("--db-host", default="odoo-db")
    parser.add_argument("--db-user", default="odoo")
    parser.add_argument("--db-password", default="odoo_sandbox_local")
    parser.add_argument("--env-out", type=Path, default=REPO_ROOT / ".env.odoo")
    args = parser.parse_args()

    with CATALOG_CSV.open("r", encoding="utf-8", newline="") as handle:
        products = list(csv.DictReader(handle))

    seed = {
        "partners": [
            {"ref": "ERP-PARTNER-NORD", "name": "Atelier Nord"},
            {"ref": "ERP-PARTNER-SUD", "name": "Atelier Sud"},
        ],
        "products": products,
    }

    cmd = [
        "docker",
        "compose",
        "--profile",
        "odoo",
        "exec",
        "-T",
        "-e",
        f"DEVISMATCH_ODOO_SEED={json.dumps(seed, ensure_ascii=False)}",
        "odoo",
        "odoo",
        "shell",
        f"--db_host={args.db_host}",
        f"--db_user={args.db_user}",
        f"--db_password={args.db_password}",
        "-d",
        args.db,
        "--no-http",
        "--log-level=warn",
    ]
    res = subprocess.run(cmd, input=ODOO_SHELL_SCRIPT.encode("utf-8"), capture_output=True)
    stdout = res.stdout.decode("utf-8", "replace")
    if res.returncode != 0:
        sys.stderr.write(res.stderr.decode("utf-8", "replace"))
        sys.stderr.write(stdout)
        return res.returncode

    marker = "__SEED_RESULT__"
    result_line = next((ln for ln in stdout.splitlines() if ln.startswith(marker)), None)
    if result_line is None:
        sys.stderr.write("Did not receive seed result marker from odoo shell.\n")
        sys.stderr.write(stdout)
        return 1

    data = json.loads(result_line[len(marker) :])
    api_key = str(data.pop("api_key")).strip()
    if not api_key:
        sys.stderr.write("Odoo returned an empty API key.\n")
        return 1

    env_content = (
        "# Local Odoo 19 sandbox credentials (gitignored via .env.*)\n"
        f"ODOO_URL={args.url}\n"
        f"ODOO_DB={args.db}\n"
        f"ODOO_API_KEY={api_key}\n"
        "ODOO_TIMEOUT_SECONDS=10.0\n"
    )
    args.env_out.write_text(env_content, encoding="utf-8", newline="\n")
    data["env_file_written"] = str(args.env_out.relative_to(REPO_ROOT))
    data["api_key_length"] = len(api_key)
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
