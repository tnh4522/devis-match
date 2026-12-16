import csv
import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.catalog.ingest import (
    AliasRow,
    CatalogBundle,
    CatalogIngestError,
    CustomerRow,
    ProductRow,
    ingest_catalog,
    ingest_catalog_bundle,
    load_catalog_bundle,
)
from app.catalog.ingest import main as ingest_main
from app.catalog.models import (
    CatalogImportRun,
    CatalogVersion,
    Customer,
    CustomerAlias,
    Product,
)
from app.catalog.normalize import normalize_client_ref, parse_eur_to_cents
from app.catalog.repository import find_alias, get_active_catalog_version
from app.db.session import build_session_factory

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CATALOG_DIR = REPO_ROOT / "data" / "catalog"


def _counts(session_factory: sessionmaker[Session]) -> tuple[int, int, int, int]:
    with session_factory() as session:
        return (
            session.scalar(select(func.count(CatalogVersion.id))) or 0,
            session.scalar(select(func.count(Customer.id))) or 0,
            session.scalar(select(func.count(Product.id))) or 0,
            session.scalar(select(func.count(CustomerAlias.id))) or 0,
        )


def _copy_catalog_dir(dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("customers.csv", "catalog.csv", "aliases.csv"):
        shutil.copy2(REAL_CATALOG_DIR / name, dest / name)
    return dest


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12", 1200),
        ("12.00", 1200),
        ("8.80", 880),
        ("8,03", 803),
        ("1 234,56", 123456),
        (9, 900),
        (Decimal("11.18"), 1118),
    ],
)
def test_parse_eur_to_cents_valid(raw: str | int | Decimal, expected: int) -> None:
    assert parse_eur_to_cents(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "0", "-5", "12.345", "abc", "NaN", "Infinity", 12.0, True, False],
)
def test_parse_eur_to_cents_rejects_invalid(raw: object) -> None:
    with pytest.raises(ValueError):
        parse_eur_to_cents(raw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("V-17", "V17"), ("v-17", "V17"), (" V 17 ", "V17"), ("V–17", "V17"), ("v_17", "V17")],
)
def test_normalize_client_ref(raw: str, expected: str) -> None:
    assert normalize_client_ref(raw) == expected


def test_normalize_client_ref_rejects_empty() -> None:
    with pytest.raises(ValueError):
        normalize_client_ref(" - _ ")


def test_ingest_real_catalog_and_idempotent_rerun(db_engine: Engine) -> None:
    factory = build_session_factory(db_engine)

    first = ingest_catalog(factory, REAL_CATALOG_DIR, notes="initial")
    assert first.status == "SUCCEEDED"
    assert first.version_code == "v1"
    assert (first.customers_count, first.products_count, first.aliases_count) == (2, 120, 12)
    assert _counts(factory) == (1, 2, 120, 12)

    # Verify exact cent parsing for previously noisy IEEE-754 price (8.80) and key SKUs.
    with factory() as session:
        version = get_active_catalog_version(session)
        assert version is not None
        p_880 = session.scalar(
            select(Product).where(
                Product.catalog_version_id == version.id,
                Product.sku == "CHC-04-016-A2",
            )
        )
        assert p_880 is not None
        assert p_880.price_cents_box == 880

        nord_v17 = find_alias(
            session,
            catalog_version_id=version.id,
            customer_id="cust_atelier_nord",
            raw_ref="v 17",
        )
        sud_v17 = find_alias(
            session,
            catalog_version_id=version.id,
            customer_id="cust_atelier_sud",
            raw_ref="V-17",
        )
        assert nord_v17 is not None and nord_v17[1].sku == "CHC-06-020-A2"
        assert sud_v17 is not None and sud_v17[1].sku == "CHC-06-020-A4"
        assert nord_v17[0].raw_ref == "V-17"
        assert nord_v17[0].normalized_ref == "V17"

    # Re-ingesting identical data must be a strict no-op on catalog state tables.
    second = ingest_catalog(factory, REAL_CATALOG_DIR)
    assert second.status == "SKIPPED_NOOP"
    assert second.catalog_version_id == first.catalog_version_id
    assert second.source_hash == first.source_hash
    assert _counts(factory) == (1, 2, 120, 12)


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate_sku",
        "duplicate_spec",
        "duplicate_alias_normalized",
        "alias_missing_sku",
        "alias_missing_customer",
        "alias_wrong_customer_name",
        "blank_price",
        "negative_price",
        "zero_price",
        "subcent_price",
        "zero_pack_qty",
        "bad_header",
    ],
)
def test_faulty_batch_preserves_existing_data(
    db_engine: Engine, tmp_path: Path, mutation: str
) -> None:
    factory = build_session_factory(db_engine)
    initial = ingest_catalog(factory, REAL_CATALOG_DIR)
    assert _counts(factory) == (1, 2, 120, 12)

    bad_dir = _copy_catalog_dir(tmp_path / mutation)
    if mutation == "duplicate_sku":
        with (bad_dir / "catalog.csv").open("a", encoding="utf-8", newline="") as f:
            f.write("CHC-06-020-A2,Dup,CHC,6,20,A2,100,12.00\n")
    elif mutation == "duplicate_spec":
        with (bad_dir / "catalog.csv").open("a", encoding="utf-8", newline="") as f:
            f.write("CHC-06-020-A2-DUP,Dup spec,CHC,6,20,A2,100,12.00\n")
    elif mutation == "duplicate_alias_normalized":
        with (bad_dir / "aliases.csv").open("a", encoding="utf-8", newline="") as f:
            f.write("cust_atelier_nord,Atelier Nord,v 17,CHC-06-020-A4\n")
    elif mutation == "alias_missing_sku":
        with (bad_dir / "aliases.csv").open("a", encoding="utf-8", newline="") as f:
            f.write("cust_atelier_nord,Atelier Nord,Z-99,DOES-NOT-EXIST\n")
    elif mutation == "alias_missing_customer":
        with (bad_dir / "aliases.csv").open("a", encoding="utf-8", newline="") as f:
            f.write("cust_unknown,Unknown,Z-99,CHC-06-020-A2\n")
    elif mutation == "alias_wrong_customer_name":
        with (bad_dir / "aliases.csv").open("a", encoding="utf-8", newline="") as f:
            f.write("cust_atelier_nord,Atelier Sud,Z-99,CHC-06-020-A2\n")
    elif mutation in {"blank_price", "negative_price", "zero_price", "subcent_price"}:
        val = {
            "blank_price": "",
            "negative_price": "-10.00",
            "zero_price": "0",
            "subcent_price": "12.345",
        }[mutation]
        cat_path = bad_dir / "catalog.csv"
        rows = list(csv.DictReader(cat_path.open("r", encoding="utf-8")))
        rows[0]["price_eur_box"] = val
        with cat_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    elif mutation == "zero_pack_qty":
        cat_path = bad_dir / "catalog.csv"
        rows = list(csv.DictReader(cat_path.open("r", encoding="utf-8")))
        rows[0]["pack_qty"] = "0"
        with cat_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    elif mutation == "bad_header":
        (bad_dir / "customers.csv").write_text("id,name\ncust_x,X\n", encoding="utf-8")

    with pytest.raises(CatalogIngestError):
        ingest_catalog(factory, bad_dir)

    assert _counts(factory) == (1, 2, 120, 12)
    with factory() as session:
        active = get_active_catalog_version(session)
        assert active is not None and active.id == initial.catalog_version_id
        failed_runs = session.scalar(
            select(func.count(CatalogImportRun.id)).where(CatalogImportRun.status == "FAILED")
        )
        assert failed_runs == 1


def test_db_level_transaction_rolls_back_new_customer_and_products(db_engine: Engine) -> None:
    factory = build_session_factory(db_engine)
    initial = ingest_catalog(factory, REAL_CATALOG_DIR)

    # Bypass CSV validator with an unvalidated bundle whose alias violates composite FK.
    bad_bundle = CatalogBundle(
        customers=(
            CustomerRow("cust_atelier_nord", "Atelier Nord"),
            CustomerRow("cust_ghost", "Ghost Should Roll Back"),
        ),
        products=(
            ProductRow("CHC-04-012-A2", "Vis", "CHC", 4, 12, "A2", 100, 800),
        ),
        aliases=(
            AliasRow("cust_ghost", "Ghost Should Roll Back", "G-1", "G1", "MISSING-SKU"),
        ),
    )

    with pytest.raises(CatalogIngestError):
        ingest_catalog_bundle(factory, bad_bundle, "a" * 64)

    assert _counts(factory) == (1, 2, 120, 12)
    with factory() as session:
        assert session.get(Customer, "cust_ghost") is None
        active = get_active_catalog_version(session)
        assert active is not None and active.id == initial.catalog_version_id


def test_cross_version_alias_fk_rejected_by_database(db_engine: Engine) -> None:
    factory = build_session_factory(db_engine)
    ingest_catalog(factory, REAL_CATALOG_DIR)

    v2_bundle = CatalogBundle(
        customers=(CustomerRow("cust_atelier_nord", "Atelier Nord"),),
        products=(ProductRow("CHC-04-012-A2", "Vis", "CHC", 4, 12, "A2", 100, 800),),
        aliases=(),
    )
    v2 = ingest_catalog_bundle(factory, v2_bundle, "b" * 64)

    # CHC-06-020-A2 exists in v1, NOT in v2. DB composite FK must reject alias in v2.
    with factory() as session:
        session.add(
            CustomerAlias(
                catalog_version_id=v2.catalog_version_id,
                customer_id="cust_atelier_nord",
                raw_ref="V-17",
                normalized_ref="V17",
                sku="CHC-06-020-A2",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_version_swap_and_reactivation(db_engine: Engine, tmp_path: Path) -> None:
    factory = build_session_factory(db_engine)
    v1 = ingest_catalog(factory, REAL_CATALOG_DIR)

    v2_dir = _copy_catalog_dir(tmp_path / "v2")
    cat_path = v2_dir / "catalog.csv"
    rows = list(csv.DictReader(cat_path.open("r", encoding="utf-8")))
    for row in rows:
        if row["sku"] == "CHC-06-020-A2":
            row["price_eur_box"] = "15.00"
    with cat_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    v2 = ingest_catalog(factory, v2_dir, notes="price bump")
    assert v2.status == "SUCCEEDED"
    assert v2.version_code == "v2"
    assert _counts(factory) == (2, 2, 240, 24)

    with factory() as session:
        active_versions = list(
            session.scalars(select(CatalogVersion).where(CatalogVersion.is_active.is_(True))).all()
        )
        assert [v.version_code for v in active_versions] == ["v2"]

    reactivated = ingest_catalog(factory, REAL_CATALOG_DIR)
    assert reactivated.status == "REACTIVATED"
    assert reactivated.catalog_version_id == v1.catalog_version_id
    assert _counts(factory) == (2, 2, 240, 24)


def test_bundle_hash_is_order_independent(tmp_path: Path) -> None:
    _, h1 = load_catalog_bundle(REAL_CATALOG_DIR)
    rev_dir = _copy_catalog_dir(tmp_path / "reversed")
    cat_path = rev_dir / "catalog.csv"
    rows = list(csv.DictReader(cat_path.open("r", encoding="utf-8")))
    rows.reverse()
    with cat_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)
    _, h2 = load_catalog_bundle(rev_dir)
    assert h1 == h2


def test_ingest_cli_exit_codes(tmp_path: Path) -> None:
    db_file = tmp_path / "cli.sqlite3"
    db_url = f"sqlite:///{db_file.as_posix()}"
    from app.db.base import Base
    from app.db.session import build_engine

    engine = build_engine(db_url)
    Base.metadata.create_all(bind=engine)
    engine.dispose()

    assert ingest_main(["--data-dir", str(REAL_CATALOG_DIR), "--database-url", db_url]) == 0
    assert ingest_main(["--data-dir", str(tmp_path / "missing"), "--database-url", db_url]) == 1
