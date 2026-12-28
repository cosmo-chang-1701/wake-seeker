import socket
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from api import db
from api.db import Database, connect
from api.dependencies import get_database, get_pipeline_config, get_service_config
from api.errors import ApiError
from api.main import create_app
from api.schemas.common import ItemList
from api.service_config import DEFAULT_CONFIG_PATH, load_service_config

_SECRET = "secret-detail-7f3a"


def _app_with_temporary_routes() -> FastAPI:
    app = create_app()

    @app.get("/temporary/api-error")
    def raise_api_error() -> None:
        raise ApiError(409, "temporary_conflict", "暫時性衝突")

    @app.get("/temporary/validation")
    def validate(limit: int, offset: int) -> None:
        return None

    @app.get("/temporary/http-error")
    def raise_http_error() -> None:
        raise HTTPException(status_code=418, detail=_SECRET)

    @app.get("/temporary/crash")
    def crash() -> None:
        raise RuntimeError(_SECRET)

    @app.get("/temporary/database")
    def use_database(database: Annotated[Database, Depends(get_database)]) -> str:
        # 只讀屬性不查詢：SQLite 連線尚不可跨執行緒
        return database.dialect

    @app.get("/temporary/write")
    def write(database: Annotated[Database, Depends(get_database)]) -> None:
        database.execute("CREATE TABLE temporary_write (id INTEGER)")

    @app.get("/temporary/operational-error")
    def fail_query(database: Annotated[Database, Depends(get_database)]) -> None:
        database.fetch_all("SELECT * FROM missing_table_7f3a")

    return app


@pytest.fixture
def temporary_client() -> Iterator[TestClient]:
    client = TestClient(
        _app_with_temporary_routes(),
        base_url="http://localhost",
        raise_server_exceptions=False,
    )
    try:
        yield client
    finally:
        client.close()


@pytest.mark.parametrize(
    ("method", "path", "status_code", "code"),
    [
        ("GET", "/temporary/api-error", 409, "temporary_conflict"),
        ("GET", "/temporary/validation", 422, "invalid_request"),
        ("GET", "/api/unknown", 404, "not_found"),
        ("GET", "/healthz/", 404, "not_found"),
        ("POST", "/healthz", 405, "method_not_allowed"),
        ("GET", "/temporary/http-error", 418, "http_error"),
        ("GET", "/temporary/crash", 500, "internal_error"),
    ],
)
def test_errors_use_unified_body(
    temporary_client: TestClient, method: str, path: str, status_code: int, code: str
) -> None:
    response = temporary_client.request(method, path, follow_redirects=False)

    assert response.status_code == status_code
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code
    assert body["error"]["message"]
    assert _SECRET not in response.text


def test_method_not_allowed_keeps_allow_header(temporary_client: TestClient) -> None:
    assert temporary_client.post("/healthz").headers["allow"] == "GET"


def test_validation_error_names_fields_without_echoing_input(
    temporary_client: TestClient,
) -> None:
    response = temporary_client.get("/temporary/validation", params={"limit": _SECRET})

    message = response.json()["error"]["message"]
    assert "query.limit" in message
    assert "query.offset" in message
    assert _SECRET not in response.text


def test_unreachable_database_returns_503_without_url(
    temporary_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"postgresql://someone:{_SECRET}@127.0.0.1:{port}/nowhere?connect_timeout=2"
    monkeypatch.setenv("DATABASE_URL", url)

    response = temporary_client.get("/temporary/database")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    for fragment in (url, _SECRET, "127.0.0.1", str(port)):
        assert fragment not in response.text


def test_locked_sqlite_returns_503_without_driver_text(
    temporary_client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "busy.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    monkeypatch.setattr(db, "SQLITE_BUSY_TIMEOUT_S", 0.05)
    holder = sqlite3.connect(path, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        response = temporary_client.get("/temporary/write")
    finally:
        holder.close()

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "忙碌" in response.json()["error"]["message"]
    assert "locked" not in response.text


def test_other_sqlite_operational_error_stays_500_and_reaches_the_server(
    temporary_client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'broken.db'}")

    response = temporary_client.get("/temporary/operational-error")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "missing_table" not in response.text
    # 例外須繼續往伺服器拋出，才會記入日誌
    with pytest.raises(sqlite3.OperationalError, match="missing_table"):
        TestClient(temporary_client.app, base_url="http://localhost").get(
            "/temporary/operational-error"
        )


def test_get_database_closes_the_connection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'dependency.db'}")
    dependency = get_database()
    database = next(dependency)

    assert next(dependency, None) is None
    with pytest.raises(sqlite3.ProgrammingError):
        database.fetch_all("SELECT 1")


def test_startup_applies_migrations_and_can_repeat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    url = f"sqlite:///{tmp_path / 'startup.db'}"
    monkeypatch.setenv("DATABASE_URL", url)

    for _ in range(2):
        with TestClient(create_app(), base_url="http://localhost") as client:
            assert client.get("/healthz").status_code == 200

    database = connect(url)
    try:
        assert database.fetch_all("SELECT version FROM schema_migrations")
        assert database.fetch_all("SELECT COUNT(*) AS total FROM raw_messages") == [{"total": 0}]
    finally:
        database.close()


def test_startup_without_database_url_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(RuntimeError, match="DATABASE_URL"), TestClient(create_app()):
        pass


def test_client_fixture_uses_the_test_database(client: TestClient, database: Database) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    assert app.dependency_overrides[get_database]() is database


def test_module_client_fixture_uses_the_shared_database(
    module_client: TestClient, module_database: Database
) -> None:
    app = module_client.app
    assert isinstance(app, FastAPI)
    assert app.dependency_overrides[get_database]() is module_database


def test_service_config_values_are_cached() -> None:
    config = get_service_config()

    assert config.ingest.max_upload_bytes == 50 * 1024 * 1024
    assert config.stations.heartbeat_stale_after_s == 300
    assert config.dashboard.trend_window_h == 24
    assert get_service_config() is config
    assert get_pipeline_config() is get_pipeline_config()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("trend_window_h = 24", ""),
        ("trend_window_h = 24", "trend_window_h = 24\nunknown_key = 1"),
        ("[dashboard]\n", "[unknown]\n"),
    ],
)
def test_service_config_rejects_missing_or_extra_keys(
    tmp_path: Path, old: str, new: str
) -> None:
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    assert old in text
    path = tmp_path / "service.toml"
    path.write_text(text.replace(old, new), encoding="utf-8")

    with pytest.raises(TypeError):
        load_service_config(path)


def test_item_list_validates_item_type() -> None:
    assert ItemList[int](items=[1, 2], total=2).model_dump() == {"items": [1, 2], "total": 2}
