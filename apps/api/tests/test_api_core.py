import logging
import os
import socket
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

import psycopg
import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from api import db
from api.db import Database, connect
from api.dependencies import get_database, get_pipeline_config, get_service_config
from api.errors import ApiError
from api.main import create_app
from api.schemas.common import ItemList
from api.service_config import DEFAULT_CONFIG_PATH, load_service_config

_SECRET = "secret-detail-7f3a"
_PASSWORD = "pw-9c41d7"


class _Number(BaseModel):
    value: int


def _server_log(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name == "api.errors"]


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
    def use_database(database: Annotated[Database, Depends(get_database, scope="function")]) -> str:
        # 只讀屬性不查詢：SQLite 連線尚不可跨執行緒
        return database.dialect

    @app.get("/temporary/write")
    def write(database: Annotated[Database, Depends(get_database, scope="function")]) -> None:
        database.execute("CREATE TABLE temporary_write (id INTEGER)")

    @app.get("/temporary/operational-error")
    def fail_query(database: Annotated[Database, Depends(get_database, scope="function")]) -> None:
        database.fetch_all("SELECT * FROM missing_table_7f3a")

    @app.get("/temporary/psycopg/{name}")
    def raise_psycopg_error(name: str) -> None:
        raise getattr(psycopg.errors, name)(_SECRET)

    # str 轉換器可比對換行，path 轉換器不行
    @app.get("/temporary/server-error/{kind}/{tail}")
    def raise_server_error(kind: str, tail: str) -> None:
        try:
            if kind == "secrets":
                url = os.environ["DATABASE_URL"]
                raise psycopg.OperationalError(f"{url} password {_PASSWORD} host b@c.invalid")
            if kind == "straddle":
                # 機密跨在長度上限上（含前置的 "RuntimeError: " 共 14 字元）：
                # 先截斷再遮蔽會切掉 @ 與密碼尾端，使前半段漏出
                raise RuntimeError("y" * 476 + f" {_SECRET}@b.invalid")
            if kind == "straddle-password":
                raise RuntimeError("y" * 481 + _PASSWORD)
            if kind == "control":
                raise RuntimeError("first\nsecond\x1b[31m")
            if kind == "long":
                raise RuntimeError("y" * 5000)
            if kind == "validation":
                _Number.model_validate({"value": _SECRET})
            raise RuntimeError("plain cause")
        except Exception:
            # from None 只清掉 __cause__，日誌仍須取得原因
            code = "pipeline_failed" if kind == "logged" else "temporary_failure"
            status = 409 if kind == "client" else 500
            raise ApiError(status, code, "失敗") from None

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
    temporary_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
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
    [line] = _server_log(caplog)
    assert line.startswith("GET /temporary/database database_unavailable OperationalError: ")
    assert str(port) in line
    assert _SECRET not in line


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
    assert config.ingest.upload_timeout_s == 60
    assert config.database.max_connections == 20
    assert config.database.statement_timeout_s == 30
    assert config.database.lock_timeout_s == 10
    assert get_service_config() is config
    assert get_pipeline_config() is get_pipeline_config()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("trend_window_h = 24", ""),
        ("trend_window_h = 24", "trend_window_h = 24\nunknown_key = 1"),
        ("[dashboard]\n", "[unknown]\n"),
        ("lock_timeout_s = 10", ""),
        ("upload_timeout_s = 60", ""),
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


@pytest.mark.parametrize(
    ("name", "status_code", "code"),
    [
        ("LockNotAvailable", 503, "database_unavailable"),
        ("QueryCanceled", 503, "database_unavailable"),
        # 連線中斷時寫入可能已提交，不可回報為「未執行」
        ("OperationalError", 500, "internal_error"),
        ("AdminShutdown", 500, "internal_error"),
    ],
)
def test_only_database_timeouts_are_retryable(
    temporary_client: TestClient, name: str, status_code: int, code: str
) -> None:
    response = temporary_client.get(f"/temporary/psycopg/{name}")

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
    assert _SECRET not in response.text


def test_server_error_is_logged_with_its_hidden_cause(
    temporary_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    temporary_client.get("/temporary/server-error/plain/x", params={"token": _SECRET})

    assert _server_log(caplog) == [
        "GET /temporary/server-error/plain/x temporary_failure RuntimeError: plain cause"
    ]
    [record] = [record for record in caplog.records if record.name == "api.errors"]
    assert record.levelno == logging.ERROR
    assert record.exc_info is None


@pytest.mark.parametrize("kind", ["client", "logged"])
def test_client_errors_and_already_logged_errors_add_no_line(
    temporary_client: TestClient, caplog: pytest.LogCaptureFixture, kind: str
) -> None:
    temporary_client.get(f"/temporary/server-error/{kind}/x")

    assert _server_log(caplog) == []


@pytest.mark.parametrize(
    "url",
    [
        f"postgresql://someone:{_PASSWORD}@db.invalid/nowhere",
        "postgresql://",
    ],
)
def test_server_log_redacts_connection_secrets(
    temporary_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    url: str,
) -> None:
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("PGPASSWORD", _PASSWORD)

    temporary_client.get("/temporary/server-error/secrets/x")

    [line] = _server_log(caplog)
    assert "OperationalError" in line
    for fragment in (url, _PASSWORD, "b@c.invalid"):
        assert fragment not in line


def test_server_log_stays_on_one_line(
    temporary_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    temporary_client.get("/temporary/server-error/control/a%0Aforged%1B")

    [line] = _server_log(caplog)
    assert line.isprintable()
    assert "a\\nforged\\x1b" in line
    assert "first\\nsecond\\x1b" in line


def test_server_log_caps_caller_and_cause_text(
    temporary_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    temporary_client.get(f"/temporary/server-error/long/{'z' * 5000}")

    [line] = _server_log(caplog)
    assert len(line) < 800
    # 長路徑不可把原因擠掉
    assert "RuntimeError: yyy" in line


def test_server_log_omits_validation_input(
    temporary_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    temporary_client.get("/temporary/server-error/validation/x")

    [line] = _server_log(caplog)
    assert line.endswith("ValidationError: value")
    assert _SECRET not in line


@pytest.mark.parametrize("kind", ["straddle", "straddle-password"])
def test_server_log_redacts_before_truncating(
    temporary_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kind: str,
) -> None:
    monkeypatch.setenv("PGPASSWORD", _PASSWORD)

    temporary_client.get(f"/temporary/server-error/{kind}/x")

    [line] = _server_log(caplog)
    for fragment in (_SECRET[:8], _PASSWORD[:4]):
        assert fragment not in line


def test_server_log_omits_malformed_database_url_parse_error_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret_fragment = "sec%zzret"
    monkeypatch.setenv(
        "DATABASE_URL", f"postgresql://someone:{secret_fragment}@db.invalid/nowhere"
    )

    response = TestClient(create_app(), base_url="http://localhost").get("/readyz")

    assert response.status_code == 503
    [line] = _server_log(caplog)
    assert "ProgrammingError" in line
    for fragment in (secret_fragment, "sec%", "zzret", "invalid percent-encoded"):
        assert fragment not in line
