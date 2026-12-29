import asyncio
import os
import socket
import sqlite3
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Annotated, Any

import httpx2
import psycopg
import pytest
from fastapi import Depends
from fastapi.exceptions import DependencyScopeError
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from api import db, dependencies
from api.db import (
    Database,
    apply_migrations,
    connect,
    is_database_busy,
    redact_connection_secrets,
)
from api.dependencies import get_database, get_service_config
from api.errors import ApiError
from api.main import create_app
from api.pipeline.config import load_pipeline_config
from api.pipeline.runner import run_pipeline
from api.tests.factories import make_batch, message, rf

_Db = Annotated[Database, Depends(get_database, scope="function")]

@pytest.fixture
def sqlite_database(tmp_path: Path) -> Iterator[Database]:
    database = connect(f"sqlite:///{tmp_path / 'limits.db'}")
    database.execute("CREATE TABLE item (id INTEGER PRIMARY KEY)")
    try:
        yield database
    finally:
        database.close()


def _require_postgresql(database: Database) -> None:
    if database.dialect != "postgresql":
        pytest.skip("僅 PostgreSQL 有語句與鎖等待期限")


def _setting(database: Database, name: str) -> str:
    return str(database.fetch_all("SELECT current_setting(?) AS value", (name,))[0]["value"])


class _Connections:
    """追蹤 get_database 開啟與關閉的連線。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.open: set[Database] = set()
        self.opened = 0
        self.peak = 0
        monkeypatch.setattr(dependencies, "connect", self._connect)

    def _connect(self, url: str) -> Database:
        database = connect(url)
        close = database.close

        def tracking_close() -> None:
            close()
            self.open.discard(database)

        database.close = tracking_close  # type: ignore[method-assign]
        self.open.add(database)
        self.opened += 1
        self.peak = max(self.peak, len(self.open))
        return database


def test_connection_limit_is_shared_by_all_routes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'slots.db'}")
    limit = get_service_config().database.max_connections
    total = limit + 5
    connections = _Connections(monkeypatch)

    async def scenario() -> list[int]:
        release = asyncio.Event()
        app = create_app()

        async def hold() -> None:
            await release.wait()

        # 兩個路由都沒有自行宣告上限，名額仍須合併計算
        @app.get("/temporary/first")
        async def first(database: _Db) -> None:
            await hold()

        @app.get("/temporary/second")
        async def second(database: _Db) -> None:
            await hold()
            raise ApiError(409, "temporary_conflict", "暫時性衝突")

        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://localhost") as http:
            requests = [
                asyncio.create_task(http.get(f"/temporary/{('first', 'second')[index % 2]}"))
                for index in range(total)
            ]
            async with asyncio.timeout(10):
                while len(connections.open) < limit:
                    await asyncio.sleep(0.01)
            # 讓超出上限的請求有機會違規開啟連線
            await asyncio.sleep(0.3)
            assert connections.opened == limit
            health = await asyncio.wait_for(http.get("/healthz"), timeout=5)
            assert health.status_code == 200
            release.set()
            responses = await asyncio.wait_for(asyncio.gather(*requests), timeout=10)
        return [response.status_code for response in responses]

    statuses = asyncio.run(scenario())

    assert statuses == [(200, 409)[index % 2] for index in range(total)]
    assert (connections.peak, connections.opened, len(connections.open)) == (limit, total, 0)


def test_connection_slot_is_free_before_the_response_body_is_sent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    url = f"sqlite:///{tmp_path / 'slow.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    migrated = connect(url)
    apply_migrations(migrated)
    migrated.close()
    limit = get_service_config().database.max_connections
    connections = _Connections(monkeypatch)

    async def scenario() -> list[int]:
        app = create_app()
        resume = asyncio.Event()
        sending = 0

        async def slow_reader(scope: Scope, receive: Receive, send: Send) -> None:
            async def slow_send(message: Message) -> None:
                nonlocal sending
                if message["type"] == "http.response.body":
                    sending += 1
                    await resume.wait()
                await send(message)

            await app(scope, receive, slow_send)

        base = "http://localhost"
        async with (
            httpx2.AsyncClient(transport=httpx2.ASGITransport(slow_reader), base_url=base) as slow,
            httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=base) as other,
        ):
            waiting = [asyncio.create_task(slow.get("/api/vessels")) for _ in range(limit)]
            async with asyncio.timeout(10):
                while sending < limit:
                    await asyncio.sleep(0.01)
            assert not connections.open
            # 名額若仍被接收緩慢的回應占住，這個請求會一直等待
            extra = await asyncio.wait_for(other.get("/api/vessels"), timeout=5)
            resume.set()
            responses = await asyncio.wait_for(asyncio.gather(*waiting), timeout=10)
        return [response.status_code for response in (*responses, extra)]

    assert asyncio.run(scenario()) == [200] * (limit + 1)


def test_route_without_function_scope_is_rejected_at_startup() -> None:
    app = create_app()

    with pytest.raises(DependencyScopeError):

        @app.get("/temporary/request-scope")
        def use(database: Annotated[Database, Depends(get_database)]) -> None:
            return None


def test_connection_limit_is_skipped_when_get_database_is_overridden(
    sqlite_database: Database,
) -> None:
    app = create_app()
    app.dependency_overrides[get_database] = lambda: sqlite_database

    @app.get("/temporary/override")
    def use(database: _Db) -> bool:
        return database is sqlite_database

    async def scenario() -> Any:
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://localhost") as http:
            return (await http.get("/temporary/override")).json()

    assert asyncio.run(scenario()) is True


def test_get_database_applies_the_configured_timeouts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'timeouts.db'}")
    calls: list[dict[str, int]] = []
    monkeypatch.setattr(Database, "set_timeouts", lambda self, **kwargs: calls.append(kwargs))

    for _ in get_database():
        assert calls == [{"statement_s": 30, "lock_s": 10}]


def test_timeouts_are_ignored_on_sqlite(sqlite_database: Database) -> None:
    sqlite_database.set_timeouts(statement_s=1, lock_s=1)

    assert sqlite_database.fetch_all("SELECT 1 AS one") == [{"one": 1}]


_CONNECT_DEFAULTS = {
    "connect_timeout": 5,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
    "tcp_user_timeout": 60_000,
}


@pytest.fixture
def clean_pg_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PGCONNECT_TIMEOUT", "PGSERVICE", "PGSERVICEFILE"):
        monkeypatch.delenv(name, raising=False)


def _connect_parameters(monkeypatch: pytest.MonkeyPatch, url: str) -> dict[str, Any]:
    """攔下實際連線，回傳除固定選項外帶給驅動程式的參數。"""
    captured: list[tuple[str, dict[str, Any]]] = []

    def fake_connect(conninfo: str, **kwargs: Any) -> object:
        captured.append((conninfo, kwargs))
        return object()

    monkeypatch.setattr(psycopg, "connect", fake_connect)

    connect(url)

    [(conninfo, kwargs)] = captured
    assert conninfo == url
    return {k: v for k, v in kwargs.items() if k not in ("autocommit", "row_factory")}


@pytest.mark.parametrize(
    ("url", "environment", "omitted"),
    [
        ("postgresql://db.invalid/name", {}, set()),
        ("postgresql://", {}, set()),
        ("postgresql://db.invalid/name?connect_timeout=30", {}, {"connect_timeout"}),
        ("postgresql://db.invalid/name", {"PGCONNECT_TIMEOUT": "30"}, {"connect_timeout"}),
        ("postgresql://db.invalid/name", {"PGCONNECT_TIMEOUT": ""}, set()),
        (
            "postgresql://db.invalid/name?keepalives_idle=5&tcp_user_timeout=0",
            {},
            {"keepalives_idle", "tcp_user_timeout"},
        ),
        (
            "postgresql://db.invalid/name?keepalives_interval=1&keepalives_count=9",
            {},
            {"keepalives_interval", "keepalives_count"},
        ),
        ("postgresql://?service=synthetic", {}, set(_CONNECT_DEFAULTS)),
        (
            "postgresql://db.invalid/name?service=synthetic&keepalives_idle=5",
            {},
            set(_CONNECT_DEFAULTS),
        ),
        # 只看連線參數，名稱裡出現 service 不算
        ("postgresql://db.invalid/service", {}, set()),
    ],
)
@pytest.mark.usefixtures("clean_pg_environment")
def test_connect_defaults_yield_to_url_and_environment(
    monkeypatch: pytest.MonkeyPatch, url: str, environment: dict[str, str], omitted: set[str]
) -> None:
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    parameters = _connect_parameters(monkeypatch, url)

    assert parameters == {k: v for k, v in _CONNECT_DEFAULTS.items() if k not in omitted}


@pytest.mark.usefixtures("clean_pg_environment")
def test_connect_defaults_yield_to_the_service_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    service_file = tmp_path / "pg_service.conf"
    service_file.write_text("[synthetic]\nkeepalives_idle=99\n", encoding="utf-8")
    monkeypatch.setenv("PGSERVICEFILE", str(service_file))
    monkeypatch.setenv("PGSERVICE", "synthetic")

    parameters = _connect_parameters(monkeypatch, "postgresql://db.invalid/name")

    assert parameters == {k: v for k, v in _CONNECT_DEFAULTS.items() if k != "keepalives_idle"}


@pytest.mark.usefixtures("clean_pg_environment")
def test_connecting_to_a_silent_server_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    # libpq 的最小值為 2 秒
    monkeypatch.setattr(db, "CONNECT_TIMEOUT_S", 2)
    with socket.socket() as silent:
        # 只接受 TCP 連線而不回應任何內容
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        port = silent.getsockname()[1]
        started = time.monotonic()
        with pytest.raises(psycopg.OperationalError):
            connect(
                f"postgresql://someone@127.0.0.1:{port}/nowhere?sslmode=disable&gssencmode=disable"
            )

    assert time.monotonic() - started < 10


@pytest.mark.parametrize("depth", [2, 3])
def test_nested_transaction_keeps_the_error_after_sqlite_rolled_back(
    sqlite_database: Database, depth: int
) -> None:
    def run(level: int) -> None:
        with sqlite_database.transaction():
            if level < depth:
                run(level + 1)
                return
            sqlite_database.execute("INSERT INTO item VALUES (1)")
            # OR ROLLBACK 與磁碟已滿、I/O 錯誤相同：SQLite 自行回滾整個交易
            sqlite_database.execute("INSERT OR ROLLBACK INTO item VALUES (1)")

    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        run(1)

    assert sqlite_database.fetch_all("SELECT * FROM item") == []
    # 交易層數須歸零，下一次仍可正常提交
    with sqlite_database.transaction():
        sqlite_database.execute("INSERT INTO item VALUES (2)")
    assert sqlite_database.fetch_all("SELECT * FROM item") == [{"id": 2}]


def test_nested_transaction_failure_still_keeps_the_outer_writes(
    sqlite_database: Database,
) -> None:
    with sqlite_database.transaction():
        sqlite_database.execute("INSERT INTO item VALUES (1)")
        with pytest.raises(sqlite3.IntegrityError), sqlite_database.transaction():
            sqlite_database.execute("INSERT INTO item VALUES (2)")
            sqlite_database.execute("INSERT INTO item VALUES (1)")

    assert sqlite_database.fetch_all("SELECT * FROM item") == [{"id": 1}]


def test_redaction_covers_only_tokens_with_at_and_keeps_spacing() -> None:
    message_text = "host b@c.invalid\nport\t5432  user@"

    assert redact_connection_secrets(message_text) == "host ***\nport\t5432  ***"


def test_redaction_time_grows_linearly() -> None:
    # 沒有 @ 的超長片段是回溯式規則的最壞情況：二次方耗時需數十秒以上
    long_token = "y" * 200_000
    started = time.monotonic()

    assert redact_connection_secrets(long_token) == long_token

    assert time.monotonic() - started < 2


def test_disposition_blocked_by_a_lock_changes_nothing(
    database: Database, client: TestClient, tmp_path: Path
) -> None:
    detections = [message("rf", rf(signal_strength_dbm=-70.0), "2026-01-01T06:00:05.000Z")]
    run_pipeline(database, make_batch(tmp_path, detections), load_pipeline_config())
    [event] = database.fetch_all("SELECT event_id, status FROM events")
    path = f"/api/events/{event['event_id']}/disposition"
    body = {
        "status": "confirmed",
        "expected_status": event["status"],
        "operator_role": "duty_operator",
    }
    # PostgreSQL 只鎖住該事件列；SQLite 只有整個資料庫的寫入鎖
    if database.dialect == "postgresql":
        schema = database.fetch_all("SELECT current_schema() AS name")[0]["name"]
        holder = connect(os.environ["TEST_DATABASE_URL"], search_path=schema)
        lock = "SELECT event_id FROM events WHERE event_id = ? FOR UPDATE"
        database.set_timeouts(statement_s=30, lock_s=1)
    else:
        holder = connect(f"sqlite:///{database.fetch_all('PRAGMA database_list')[0]['file']}")
        lock = "SELECT event_id FROM events WHERE event_id = ?"
        database.execute("PRAGMA busy_timeout = 50")
    try:
        with holder.transaction():
            holder.fetch_all(lock, (event["event_id"],))
            response = client.post(path, json=body)
    finally:
        holder.close()

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert database.fetch_all("SELECT event_id, status FROM events") == [event]
    assert database.fetch_all("SELECT COUNT(*) AS total FROM event_dispositions") == [{"total": 0}]
    # 鎖解除後同一請求可以成功，代表先前失敗的原因是鎖而非請求本身
    assert client.post(path, json=body).status_code == 201


def test_set_timeouts_changes_only_the_given_values(database: Database) -> None:
    _require_postgresql(database)

    database.set_timeouts(statement_s=30, lock_s=10)
    assert (_setting(database, "statement_timeout"), _setting(database, "lock_timeout")) == (
        "30s",
        "10s",
    )
    database.set_timeouts(statement_s=0)
    assert (_setting(database, "statement_timeout"), _setting(database, "lock_timeout")) == (
        "0",
        "10s",
    )


def _raises_busy(action: Callable[[], object], error_type: type[psycopg.Error]) -> None:
    with pytest.raises(error_type) as caught:
        action()
    assert is_database_busy(caught.value)


def test_statement_timeout_is_reported_as_busy(database: Database) -> None:
    _require_postgresql(database)
    database.set_timeouts(statement_s=1)

    _raises_busy(
        lambda: database.fetch_all("SELECT pg_sleep(5)"), psycopg.errors.QueryCanceled
    )


def test_lock_timeout_is_reported_as_busy(database: Database) -> None:
    _require_postgresql(database)
    schema = database.fetch_all("SELECT current_schema() AS name")[0]["name"]
    holder = connect(os.environ["TEST_DATABASE_URL"], search_path=schema)
    try:
        with holder.transaction():
            holder.execute("LOCK TABLE raw_messages IN ACCESS EXCLUSIVE MODE")
            database.set_timeouts(statement_s=30, lock_s=1)
            _raises_busy(
                lambda: database.fetch_all("SELECT COUNT(*) FROM raw_messages"),
                psycopg.errors.LockNotAvailable,
            )
    finally:
        holder.close()


def test_request_connection_has_the_configured_timeouts(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _require_postgresql(database)
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])

    for request_database in get_database():
        assert _setting(request_database, "statement_timeout") == "30s"
        assert _setting(request_database, "lock_timeout") == "10s"
