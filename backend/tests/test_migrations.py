from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from app.db.session import build_engine

BACKEND_DIR = Path(__file__).resolve().parents[1]
EXPECTED_TABLES = {
    "catalog_import_runs",
    "catalog_versions",
    "customer_aliases",
    "customers",
    "erp_exports",
    "line_decisions",
    "match_runs",
    "mock_erp_records",
    "products",
    "quote_lines",
    "quotes",
    "review_events",
    "rfq_lines",
    "rfqs",
}


def test_alembic_upgrade_and_downgrade_on_clean_db(tmp_path: Path) -> None:
    db_file = tmp_path / "alembic_clean.sqlite3"
    db_url = f"sqlite:///{db_file.as_posix()}"

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")
    engine = build_engine(db_url)
    try:
        tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert tables == EXPECTED_TABLES
    finally:
        engine.dispose()

    command.downgrade(cfg, "base")
    engine = build_engine(db_url)
    try:
        tables_after_down = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert tables_after_down == set()
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    engine = build_engine(db_url)
    try:
        tables_after_reup = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert tables_after_reup == EXPECTED_TABLES
    finally:
        engine.dispose()
