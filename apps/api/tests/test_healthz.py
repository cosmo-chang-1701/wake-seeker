import asyncio
import logging
import os
import socket
import time
from pathlib import Path
from typing import Annotated

import anyio
import httpx2
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from api import dependencies, readiness
from api.db import Database, connect
from api.dependencies import get_database, get_service_config
from api.main import app, create_app


def test_healthz_returns_ok_without_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    response = TestClient(app, base_url="http://localhost").get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_healthz_needs_no_worker_thread() -> None:
    async def scenario() -> int:
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = 1
        # 占住唯一的執行緒名額：同步端點此時只能等待
        async with limiter:
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(transport=transport, base_url="http://localhost") as http:
                response = await asyncio.wait_for(http.get("/healthz"), timeout=5)
        return response.status_code

    assert asyncio.run(scenario()) == 200


class _Probes:
    """追蹤就緒檢查開啟與關閉的連線。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, delay_s: float = 0) -> None:
        self.open = 0
        self.opened = 0
        self.peak = 0
        self._delay_s = delay_s
        monkeypatch.setattr(readiness, "connect", self._connect)

    def _connect(self, url: str) -> Database:
        database = connect(url)
        close = database.close

        def tracking_close() -> None:
            close()
            self.open -= 1

        database.close = tracking_close  # type: ignore[method-assign]
        self.open += 1
        self.opened += 1
        self.peak = max(self.peak, self.open)
        # 拉長連線存續時間，讓缺少上限時的並行探測必然重疊
        time.sleep(self._delay_s)
        return database


def _use_sqlite(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{directory / 'ready.db'}")


def _probe() -> httpx2.Response:
    return TestClient(create_app(), base_url="http://localhost").get("/readyz")


_UNAVAILABLE = {
    "error": {"code": "database_unavailable", "message": "目前無法連線資料庫，請稍後再試"}
}


def test_readyz_returns_ok_and_closes_the_connection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_sqlite(monkeypatch, tmp_path)
    probes = _Probes(monkeypatch)
    calls: list[object] = []
    fetch_all = Database.fetch_all

    def record_query(self: Database, sql: str) -> object:
        calls.append(sql)
        return fetch_all(self, sql)

    monkeypatch.setattr(Database, "set_timeouts", lambda self, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(Database, "fetch_all", record_query)

    response = _probe()

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert (probes.opened, probes.open) == (1, 0)
    # 期限須在查詢之前設定，否則對該查詢無效
    assert calls == [{"statement_s": 2, "lock_s": 2}, "SELECT 1"]


def test_readyz_returns_ok_with_postgresql(monkeypatch: pytest.MonkeyPatch) -> None:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        if os.environ.get("REQUIRE_POSTGRES_TESTS") == "1":
            pytest.fail("REQUIRE_POSTGRES_TESTS=1 但未設定 TEST_DATABASE_URL")
        pytest.skip("未設定 TEST_DATABASE_URL")
    monkeypatch.setenv("DATABASE_URL", url)
    probes = _Probes(monkeypatch)

    response = _probe()

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert (probes.opened, probes.open) == (1, 0)


def test_readyz_closes_the_connection_when_the_query_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_sqlite(monkeypatch, tmp_path)
    probes = _Probes(monkeypatch)

    def fail(self: Database, sql: str) -> None:
        raise RuntimeError("synthetic-query-detail")

    monkeypatch.setattr(Database, "fetch_all", fail)

    response = _probe()

    assert response.status_code == 503
    assert response.json() == _UNAVAILABLE
    assert (probes.opened, probes.open) == (1, 0)


def test_readyz_hides_connection_details_when_postgresql_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with socket.socket() as closed:
        # 只綁定不監聽：連線會被拒絕，且測試期間此埠不會被其他程式占用
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        monkeypatch.setenv(
            "DATABASE_URL", f"postgresql://someone:synthetic-secret@127.0.0.1:{port}/nowhere"
        )

        response = _probe()

    assert response.status_code == 503
    assert response.json() == _UNAVAILABLE
    # 回應不帶原因，伺服器端須留下恰好一行可追查、且不含密碼的紀錄
    [record] = [entry for entry in caplog.records if entry.levelno >= logging.WARNING]
    line = record.getMessage()
    assert line.startswith("GET /readyz database_unavailable OperationalError: ")
    assert "\n" not in line
    assert "synthetic-secret" not in caplog.text


@pytest.mark.parametrize("url", [None, "mysql://someone:synthetic-secret@db.invalid/name"])
def test_readyz_hides_configuration_errors(
    monkeypatch: pytest.MonkeyPatch, url: str | None
) -> None:
    if url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", url)

    response = _probe()

    assert response.status_code == 503
    assert response.json() == _UNAVAILABLE


def test_readyz_answers_while_every_request_slot_is_held(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_sqlite(monkeypatch, tmp_path)
    limit = get_service_config().database.max_connections
    held: list[Database] = []

    def tracking_connect(url: str) -> Database:
        database = connect(url)
        held.append(database)
        return database

    monkeypatch.setattr(dependencies, "connect", tracking_connect)

    async def scenario() -> int:
        release = asyncio.Event()
        application = create_app()

        @application.get("/temporary/hold")
        async def hold(
            database: Annotated[Database, Depends(get_database, scope="function")],
        ) -> None:
            await release.wait()

        transport = httpx2.ASGITransport(app=application)
        async with httpx2.AsyncClient(transport=transport, base_url="http://localhost") as http:
            requests = [asyncio.create_task(http.get("/temporary/hold")) for _ in range(limit)]
            async with asyncio.timeout(10):
                while len(held) < limit:
                    await asyncio.sleep(0.01)
            response = await asyncio.wait_for(http.get("/readyz"), timeout=5)
            release.set()
            await asyncio.wait_for(asyncio.gather(*requests), timeout=10)
        return response.status_code

    assert asyncio.run(scenario()) == 200


def test_concurrent_probes_open_one_connection_at_a_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_sqlite(monkeypatch, tmp_path)
    probes = _Probes(monkeypatch, delay_s=0.05)

    async def scenario() -> list[int]:
        transport = httpx2.ASGITransport(app=create_app())
        async with httpx2.AsyncClient(transport=transport, base_url="http://localhost") as http:
            responses = await asyncio.wait_for(
                asyncio.gather(*(http.get("/readyz") for _ in range(5))), timeout=10
            )
        return [response.status_code for response in responses]

    assert asyncio.run(scenario()) == [200] * 5
    assert (probes.peak, probes.opened, probes.open) == (1, 5, 0)


def test_concurrent_failing_probes_release_the_slot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_sqlite(monkeypatch, tmp_path)
    probes = _Probes(monkeypatch, delay_s=0.05)
    fetch_all = Database.fetch_all
    failing = True

    def query(self: Database, sql: str) -> object:
        if failing:
            raise RuntimeError("synthetic-query-detail")
        return fetch_all(self, sql)

    monkeypatch.setattr(Database, "fetch_all", query)

    async def scenario() -> tuple[list[int], int]:
        nonlocal failing
        transport = httpx2.ASGITransport(app=create_app())
        async with httpx2.AsyncClient(transport=transport, base_url="http://localhost") as http:
            failures = await asyncio.wait_for(
                asyncio.gather(*(http.get("/readyz") for _ in range(5))), timeout=10
            )
            failing = False
            # 失敗的探測若未歸還名額，這個請求會一直等待
            recovered = await asyncio.wait_for(http.get("/readyz"), timeout=5)
        return [response.status_code for response in failures], recovered.status_code

    assert asyncio.run(scenario()) == ([503] * 5, 200)
    assert (probes.peak, probes.opened, probes.open) == (1, 6, 0)
