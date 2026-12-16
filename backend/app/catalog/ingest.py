"""Transactional, idempotent catalog ingestion from split CSV files.

Usage:
    python -m app.catalog.ingest --data-dir ../data/catalog
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.catalog.models import (
    CatalogImportRun,
    CatalogVersion,
    Customer,
    CustomerAlias,
    Product,
)
from app.catalog.normalize import normalize_client_ref, parse_eur_to_cents
from app.core.config import get_settings
from app.db.session import build_engine, build_session_factory

VALID_HEADS = frozenset({"CHC", "TH", "FHC"})
VALID_GRADES = frozenset({"A2", "A4"})

CUSTOMERS_HEADERS = ["customer_id", "display_name"]
CATALOG_HEADERS = [
    "sku",
    "name_fr",
    "head",
    "thread_mm",
    "length_mm",
    "grade",
    "pack_qty",
    "price_eur_box",
]
ALIASES_HEADERS = ["customer_id", "customer", "client_ref", "sku"]

IngestStatus = Literal["SUCCEEDED", "SKIPPED_NOOP", "REACTIVATED"]


class CatalogIngestError(ValueError):
    """Raised when a catalog import batch fails validation or DB integrity."""


@dataclass(frozen=True)
class CustomerRow:
    customer_id: str
    display_name: str


@dataclass(frozen=True)
class ProductRow:
    sku: str
    name_fr: str
    head: str
    thread_mm: int
    length_mm: int
    grade: str
    pack_qty: int
    price_cents_box: int


@dataclass(frozen=True)
class AliasRow:
    customer_id: str
    customer_display_name: str
    raw_ref: str
    normalized_ref: str
    sku: str


@dataclass(frozen=True)
class CatalogBundle:
    customers: tuple[CustomerRow, ...]
    products: tuple[ProductRow, ...]
    aliases: tuple[AliasRow, ...]


@dataclass(frozen=True)
class IngestResult:
    status: IngestStatus
    source_hash: str
    catalog_version_id: int
    version_code: str
    customers_count: int
    products_count: int
    aliases_count: int


def _parse_positive_int(raw: str, *, field: str, row_num: int) -> int:
    text = raw.strip()
    if not text:
        raise CatalogIngestError(f"Row {row_num}: missing required integer for {field}")
    try:
        value = int(text)
    except ValueError as exc:
        raise CatalogIngestError(
            f"Row {row_num}: invalid integer for {field}: {raw!r}"
        ) from exc
    if value <= 0:
        raise CatalogIngestError(
            f"Row {row_num}: {field} must be strictly positive, got {value}"
        )
    return value


def _read_csv(path: Path, expected_headers: list[str]) -> list[tuple[int, dict[str, str]]]:
    if not path.is_file():
        raise CatalogIngestError(f"Required catalog file not found: {path.name}")
    if path.suffix.lower() != ".csv":
        raise CatalogIngestError(f"Only CSV files are accepted at runtime: {path.name}")

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise CatalogIngestError(f"{path.name}: file is empty")
        if list(reader.fieldnames) != expected_headers:
            raise CatalogIngestError(
                f"{path.name}: header mismatch; got {reader.fieldnames}, "
                f"expected {expected_headers}"
            )
        rows: list[tuple[int, dict[str, str]]] = []
        for row_num, raw_row in enumerate(reader, start=2):
            if None in raw_row or any(v is None for v in raw_row.values()):
                raise CatalogIngestError(
                    f"{path.name} row {row_num}: malformed column count"
                )
            if all(v.strip() == "" for v in raw_row.values()):
                continue
            rows.append((row_num, raw_row))
    return rows


def _compute_bundle_hash(bundle: CatalogBundle) -> str:
    canonical = {
        "customers": sorted(
            (asdict(c) for c in bundle.customers), key=lambda x: x["customer_id"]
        ),
        "products": sorted((asdict(p) for p in bundle.products), key=lambda x: x["sku"]),
        "aliases": sorted(
            (asdict(a) for a in bundle.aliases),
            key=lambda x: (x["customer_id"], x["normalized_ref"], x["sku"]),
        ),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _compute_fallback_hash(data_dir: Path) -> str:
    digest = hashlib.sha256()
    for name in ("customers.csv", "catalog.csv", "aliases.csv"):
        digest.update(name.encode("utf-8") + b"\0")
        file_path = data_dir / name
        if file_path.is_file():
            digest.update(file_path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def load_catalog_bundle(data_dir: Path) -> tuple[CatalogBundle, str]:
    """Read and validate customers.csv, catalog.csv, and aliases.csv."""
    if not data_dir.is_dir():
        raise CatalogIngestError(f"Catalog data directory does not exist: {data_dir}")

    customers_raw = _read_csv(data_dir / "customers.csv", CUSTOMERS_HEADERS)
    catalog_raw = _read_csv(data_dir / "catalog.csv", CATALOG_HEADERS)
    aliases_raw = _read_csv(data_dir / "aliases.csv", ALIASES_HEADERS)

    customers: list[CustomerRow] = []
    customer_by_id: dict[str, str] = {}
    seen_display_names: set[str] = set()
    for row_num, row in customers_raw:
        cid = row["customer_id"].strip()
        name = row["display_name"].strip()
        if not cid or not name:
            raise CatalogIngestError(
                f"customers.csv row {row_num}: customer_id and display_name are required"
            )
        if cid in customer_by_id:
            raise CatalogIngestError(
                f"customers.csv row {row_num}: duplicate customer_id {cid!r}"
            )
        if name in seen_display_names:
            raise CatalogIngestError(
                f"customers.csv row {row_num}: duplicate display_name {name!r}"
            )
        customer_by_id[cid] = name
        seen_display_names.add(name)
        customers.append(CustomerRow(customer_id=cid, display_name=name))

    if not customers:
        raise CatalogIngestError("customers.csv: at least one customer is required")

    products: list[ProductRow] = []
    seen_skus: set[str] = set()
    seen_specs: dict[tuple[str, int, int, str], str] = {}
    for row_num, row in catalog_raw:
        sku = row["sku"].strip()
        name_fr = row["name_fr"].strip()
        head = row["head"].strip().upper()
        grade = row["grade"].strip().upper()
        if not sku:
            raise CatalogIngestError(f"catalog.csv row {row_num}: missing sku")
        if not name_fr:
            raise CatalogIngestError(f"catalog.csv row {row_num}: missing name_fr for {sku}")
        if head not in VALID_HEADS:
            raise CatalogIngestError(
                f"catalog.csv row {row_num}: invalid head {head!r} for {sku}"
            )
        if grade not in VALID_GRADES:
            raise CatalogIngestError(
                f"catalog.csv row {row_num}: invalid grade {grade!r} for {sku}"
            )

        thread_mm = _parse_positive_int(row["thread_mm"], field="thread_mm", row_num=row_num)
        length_mm = _parse_positive_int(row["length_mm"], field="length_mm", row_num=row_num)
        pack_qty = _parse_positive_int(row["pack_qty"], field="pack_qty", row_num=row_num)
        try:
            price_cents_box = parse_eur_to_cents(row["price_eur_box"], field="price_eur_box")
        except ValueError as exc:
            raise CatalogIngestError(f"catalog.csv row {row_num} ({sku}): {exc}") from exc

        if sku in seen_skus:
            raise CatalogIngestError(f"catalog.csv row {row_num}: duplicate sku {sku!r}")
        spec = (head, thread_mm, length_mm, grade)
        if spec in seen_specs:
            raise CatalogIngestError(
                f"catalog.csv row {row_num}: duplicate configuration {spec} "
                f"(already used by {seen_specs[spec]!r})"
            )

        seen_skus.add(sku)
        seen_specs[spec] = sku
        products.append(
            ProductRow(
                sku=sku,
                name_fr=name_fr,
                head=head,
                thread_mm=thread_mm,
                length_mm=length_mm,
                grade=grade,
                pack_qty=pack_qty,
                price_cents_box=price_cents_box,
            )
        )

    if not products:
        raise CatalogIngestError("catalog.csv: at least one product is required")

    aliases: list[AliasRow] = []
    seen_alias_keys: set[tuple[str, str]] = set()
    for row_num, row in aliases_raw:
        cid = row["customer_id"].strip()
        cname = row["customer"].strip()
        raw_ref = row["client_ref"].strip()
        sku = row["sku"].strip()

        if cid not in customer_by_id:
            raise CatalogIngestError(
                f"aliases.csv row {row_num}: unknown customer_id {cid!r}"
            )
        if cname != customer_by_id[cid]:
            raise CatalogIngestError(
                f"aliases.csv row {row_num}: customer name {cname!r} does not match "
                f"customers.csv entry {customer_by_id[cid]!r} for {cid!r}"
            )
        if sku not in seen_skus:
            raise CatalogIngestError(
                f"aliases.csv row {row_num}: sku {sku!r} does not exist in catalog.csv"
            )
        try:
            normalized_ref = normalize_client_ref(raw_ref)
        except ValueError as exc:
            raise CatalogIngestError(f"aliases.csv row {row_num}: {exc}") from exc

        alias_key = (cid, normalized_ref)
        if alias_key in seen_alias_keys:
            raise CatalogIngestError(
                f"aliases.csv row {row_num}: duplicate alias ({cid!r}, {normalized_ref!r}) "
                f"from raw_ref {raw_ref!r}"
            )
        seen_alias_keys.add(alias_key)
        aliases.append(
            AliasRow(
                customer_id=cid,
                customer_display_name=cname,
                raw_ref=raw_ref,
                normalized_ref=normalized_ref,
                sku=sku,
            )
        )

    bundle = CatalogBundle(
        customers=tuple(customers),
        products=tuple(products),
        aliases=tuple(aliases),
    )
    return bundle, _compute_bundle_hash(bundle)


def _record_audit_run(
    session_factory: sessionmaker[Session],
    *,
    source_hash: str,
    status: str,
    catalog_version_id: int | None,
    customers_count: int,
    products_count: int,
    aliases_count: int,
    error_message: str | None,
    started_at: datetime,
) -> None:
    session = session_factory()
    try:
        with session.begin():
            session.add(
                CatalogImportRun(
                    source_hash=source_hash,
                    status=status,
                    catalog_version_id=catalog_version_id,
                    customers_count=customers_count,
                    products_count=products_count,
                    aliases_count=aliases_count,
                    error_message=error_message,
                    started_at=started_at,
                    finished_at=datetime.now(UTC),
                )
            )
    finally:
        session.close()


def ingest_catalog_bundle(
    session_factory: sessionmaker[Session],
    bundle: CatalogBundle,
    source_hash: str,
    *,
    notes: str | None = None,
    record_run: bool = True,
) -> IngestResult:
    """Persist a validated catalog bundle in one atomic transaction."""
    started_at = datetime.now(UTC)
    session = session_factory()
    try:
        with session.begin():
            existing = session.scalar(
                select(CatalogVersion).where(CatalogVersion.source_hash == source_hash)
            )
            if existing is not None:
                if existing.is_active:
                    status: IngestStatus = "SKIPPED_NOOP"
                else:
                    session.execute(
                        update(CatalogVersion)
                        .where(CatalogVersion.is_active.is_(True))
                        .values(is_active=False)
                    )
                    session.flush()
                    existing.is_active = True
                    existing.activated_at = datetime.now(UTC)
                    session.flush()
                    status = "REACTIVATED"

                result = IngestResult(
                    status=status,
                    source_hash=source_hash,
                    catalog_version_id=existing.id,
                    version_code=existing.version_code,
                    customers_count=len(bundle.customers),
                    products_count=len(bundle.products),
                    aliases_count=len(bundle.aliases),
                )
            else:
                # 1. Verify / insert stable customers without silently overwriting names.
                for crow in bundle.customers:
                    db_customer = session.get(Customer, crow.customer_id)
                    if db_customer is None:
                        session.add(
                            Customer(
                                id=crow.customer_id,
                                display_name=crow.display_name,
                            )
                        )
                    elif db_customer.display_name != crow.display_name:
                        raise CatalogIngestError(
                            f"Customer {crow.customer_id!r} display_name mismatch: "
                            f"DB has {db_customer.display_name!r}, batch has {crow.display_name!r}"
                        )
                session.flush()

                # 2. Create inactive catalog version first.
                current_count = session.scalar(select(func.count(CatalogVersion.id))) or 0
                next_num = current_count + 1
                version_code = f"v{next_num}"
                while (
                    session.scalar(
                        select(CatalogVersion.id).where(
                            CatalogVersion.version_code == version_code
                        )
                    )
                    is not None
                ):
                    next_num += 1
                    version_code = f"v{next_num}"

                version = CatalogVersion(
                    version_code=version_code,
                    source_hash=source_hash,
                    is_active=False,
                    notes=notes,
                )
                session.add(version)
                session.flush()

                # 3. Insert products for this version.
                session.add_all(
                    [
                        Product(
                            catalog_version_id=version.id,
                            sku=p.sku,
                            name_fr=p.name_fr,
                            head=p.head,
                            thread_mm=p.thread_mm,
                            length_mm=p.length_mm,
                            grade=p.grade,
                            pack_qty=p.pack_qty,
                            price_cents_box=p.price_cents_box,
                            currency="EUR",
                        )
                        for p in bundle.products
                    ]
                )
                session.flush()

                # 4. Insert customer aliases referencing products of the SAME version.
                session.add_all(
                    [
                        CustomerAlias(
                            catalog_version_id=version.id,
                            customer_id=a.customer_id,
                            raw_ref=a.raw_ref,
                            normalized_ref=a.normalized_ref,
                            sku=a.sku,
                        )
                        for a in bundle.aliases
                    ]
                )
                session.flush()

                # 5. All rows inserted and constrained -> atomically swap active version.
                session.execute(
                    update(CatalogVersion)
                    .where(CatalogVersion.is_active.is_(True))
                    .values(is_active=False)
                )
                session.flush()
                version.is_active = True
                version.activated_at = datetime.now(UTC)
                session.flush()

                result = IngestResult(
                    status="SUCCEEDED",
                    source_hash=source_hash,
                    catalog_version_id=version.id,
                    version_code=version.version_code,
                    customers_count=len(bundle.customers),
                    products_count=len(bundle.products),
                    aliases_count=len(bundle.aliases),
                )
    except CatalogIngestError as exc:
        if record_run:
            _record_audit_run(
                session_factory,
                source_hash=source_hash,
                status="FAILED",
                catalog_version_id=None,
                customers_count=0,
                products_count=0,
                aliases_count=0,
                error_message=str(exc),
                started_at=started_at,
            )
        raise
    except SQLAlchemyError as exc:
        err_msg = f"Database integrity error during catalog ingest: {exc.__class__.__name__}"
        if record_run:
            _record_audit_run(
                session_factory,
                source_hash=source_hash,
                status="FAILED",
                catalog_version_id=None,
                customers_count=0,
                products_count=0,
                aliases_count=0,
                error_message=err_msg,
                started_at=started_at,
            )
        raise CatalogIngestError(err_msg) from exc
    finally:
        session.close()

    if record_run:
        _record_audit_run(
            session_factory,
            source_hash=result.source_hash,
            status=result.status,
            catalog_version_id=result.catalog_version_id,
            customers_count=result.customers_count,
            products_count=result.products_count,
            aliases_count=result.aliases_count,
            error_message=None,
            started_at=started_at,
        )
    return result


def ingest_catalog(
    session_factory: sessionmaker[Session],
    data_dir: Path,
    *,
    notes: str | None = None,
    record_run: bool = True,
) -> IngestResult:
    """Load, validate, and ingest split CSV catalog files in one transaction."""
    started_at = datetime.now(UTC)
    try:
        bundle, source_hash = load_catalog_bundle(data_dir)
    except CatalogIngestError as exc:
        if record_run:
            _record_audit_run(
                session_factory,
                source_hash=_compute_fallback_hash(data_dir) if data_dir.is_dir() else "missing",
                status="FAILED",
                catalog_version_id=None,
                customers_count=0,
                products_count=0,
                aliases_count=0,
                error_message=str(exc),
                started_at=started_at,
            )
        raise

    return ingest_catalog_bundle(
        session_factory,
        bundle,
        source_hash,
        notes=notes,
        record_run=record_run,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest split DevisMatch catalog CSVs.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(get_settings().catalog_data_dir),
        help="Directory containing customers.csv, catalog.csv, aliases.csv",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Override DATABASE_URL for this import run",
    )
    parser.add_argument("--notes", type=str, default=None, help="Optional version notes")
    args = parser.parse_args(argv)

    db_url = args.database_url or get_settings().database_url
    engine = build_engine(db_url)
    try:
        factory = build_session_factory(engine)
        result = ingest_catalog(factory, args.data_dir.resolve(), notes=args.notes)
        print(json.dumps(asdict(result), indent=2))
        return 0
    except CatalogIngestError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}, indent=2), file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
