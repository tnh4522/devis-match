from collections.abc import Generator
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import get_db
from app.main import create_app


def test_health_check_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "ok",
        "erp_mode": "mock",
        "ai_mode": "off",
    }


def test_health_check_returns_503_without_leaking_credentials() -> None:
    app = create_app(
        settings=Settings(
            app_env="test",
            database_url="postgresql+psycopg://secret_user:secret_pass@localhost:5432/db",
            erp_mode="mock",
            ai_mode="off",
        )
    )

    def _broken_db() -> Generator[Session, None, None]:
        mock_session = MagicMock(spec=Session)
        mock_session.execute.side_effect = OperationalError(
            "SELECT 1", {}, Exception("password authentication failed for secret_pass")
        )
        yield mock_session

    app.dependency_overrides[get_db] = _broken_db
    with TestClient(app) as broken_client:
        response = broken_client.get("/health")

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "database": "error",
        "erp_mode": "mock",
        "ai_mode": "off",
    }
    assert "secret_pass" not in response.text
    assert "secret_user" not in response.text
