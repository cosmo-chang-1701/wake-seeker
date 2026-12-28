import pytest
from fastapi.testclient import TestClient

from api.main import app


def test_healthz_returns_ok_without_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    response = TestClient(app, base_url="http://localhost").get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
