import os
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

import app.catalog.models  # noqa: F401 — ensure ORM metadata is registered
import app.intake.models  # noqa: F401 — ensure ORM metadata is registered
import app.integrations.models  # noqa: F401 — ensure ORM metadata is registered
import app.quotes.models  # noqa: F401 — ensure ORM metadata is registered
from app.core.config import Settings
from app.db.base import Base
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app


def _reset_schema(engine: Engine) -> None:
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE mock_erp_records, erp_exports, "
                    "quote_lines, review_events, quotes, "
                    "line_decisions, match_runs, rfq_lines, rfqs, "
                    "customer_aliases, products, catalog_import_runs, "
                    "catalog_versions, customers RESTART IDENTITY CASCADE"
                )
            )
    else:
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)


@pytest.fixture()
def db_engine(tmp_path: Path) -> Generator[Engine, None, None]:
    test_url = os.environ.get("TEST_DATABASE_URL")
    if test_url:
        engine = build_engine(test_url)
        Base.metadata.create_all(bind=engine)
        _reset_schema(engine)
        try:
            yield engine
        finally:
            _reset_schema(engine)
            engine.dispose()
    else:
        db_file = tmp_path / "test_devismatch.sqlite3"
        engine = build_engine(f"sqlite:///{db_file.as_posix()}")
        Base.metadata.create_all(bind=engine)
        try:
            yield engine
        finally:
            engine.dispose()


@pytest.fixture()
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    factory = build_session_factory(db_engine)
    session = factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db_engine: Engine) -> Generator[TestClient, None, None]:
    factory = build_session_factory(db_engine)
    settings = Settings(
        app_env="test",
        database_url=str(db_engine.url),
        erp_mode="mock",
        ai_mode="off",
    )
    app = create_app(settings=settings)

    def _override_get_db() -> Generator[Session, None, None]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
