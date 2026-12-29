import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import Message

from api.db import Database
from api.dependencies import get_service_config
from api.pipeline.runner import _PIPELINE_LOCK
from api.routes import ingest
from api.service_config import (
    DashboardConfig,
    DatabaseConfig,
    IngestConfig,
    ServiceConfig,
    StationsConfig,
)
from api.tests.factories import ais, table_counts

_URL = "/api/ingest/batch"
_NDJSON = {"Content-Type": "application/x-ndjson"}
_CONTENT = (
    json.dumps(
        {
            "source": "ais",
            "received_at": "2026-01-01T00:00:05.000Z",
            "payload": json.dumps(ais()),
        }
    )
    + "\n"
).encode("utf-8")


def _raw_rows(database: Database) -> list[dict[str, Any]]:
    return database.fetch_all("SELECT * FROM raw_messages ORDER BY raw_id")


def test_same_bytes_twice_are_idempotent(client: TestClient, database: Database) -> None:
    first = client.post(_URL, content=_CONTENT, headers=_NDJSON)
    rows = _raw_rows(database)
    second = client.post(_URL, content=_CONTENT, headers=_NDJSON)

    assert first.status_code == second.status_code == 200
    digest = hashlib.sha256(_CONTENT).hexdigest()
    assert first.json() == {
        "batch_id": f"batch-{digest[:16]}",
        "content_sha256": digest,
        "message_count": 1,
        "new_count": 1,
        "run_id": first.json()["run_id"],
    }
    assert second.json()["batch_id"] == first.json()["batch_id"]
    assert second.json()["new_count"] == 0
    assert _raw_rows(database) == rows
    stored = database.fetch_all("SELECT source_name FROM ingest_batches")
    assert stored == [{"source_name": "api-upload"}]


@pytest.mark.parametrize(
    ("query", "content", "content_type", "status_code", "code"),
    [
        ("", _CONTENT, "application/json", 415, "unsupported_media_type"),
        ("", _CONTENT, "text/plain", 415, "unsupported_media_type"),
        ("", b"", "application/x-ndjson", 422, "invalid_batch"),
        ("", b"not json\n", "application/x-ndjson", 422, "invalid_batch"),
        ("", b"\xff\n", "application/x-ndjson", 422, "invalid_batch"),
        ("?source_name=a%00b", _CONTENT, "application/x-ndjson", 422, "invalid_request"),
        # 落單 surrogate 的 UTF-8 形式
        ("?source_name=%ED%A0%80", _CONTENT, "application/x-ndjson", 422, "invalid_request"),
        ("?source_name=%FF", _CONTENT, "application/x-ndjson", 422, "invalid_request"),
        (f"?source_name={'a' * 201}", _CONTENT, "application/x-ndjson", 422, "invalid_request"),
    ],
)
def test_rejected_uploads_write_nothing(
    client: TestClient,
    database: Database,
    query: str,
    content: bytes,
    content_type: str,
    status_code: int,
    code: str,
) -> None:
    response = client.post(_URL + query, content=content, headers={"Content-Type": content_type})

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
    assert set(table_counts(database).values()) == {0}


def test_longest_source_name_is_accepted(client: TestClient, database: Database) -> None:
    name = "船" * 200

    response = client.post(_URL, params={"source_name": name}, content=_CONTENT, headers=_NDJSON)

    assert response.status_code == 200
    assert database.fetch_all("SELECT source_name FROM ingest_batches") == [{"source_name": name}]


@pytest.mark.parametrize(("extra", "status_code"), [(0, 200), (-1, 413)])
def test_upload_size_limit(client: TestClient, extra: int, status_code: int) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    app.dependency_overrides[get_service_config] = lambda: ServiceConfig(
        ingest=IngestConfig(max_upload_bytes=len(_CONTENT) + extra, upload_timeout_s=60),
        stations=StationsConfig(heartbeat_stale_after_s=300),
        dashboard=DashboardConfig(trend_window_h=24),
        database=DatabaseConfig(max_connections=20, statement_timeout_s=30, lock_timeout_s=10),
    )

    response = client.post(_URL, content=_CONTENT, headers=_NDJSON)

    assert response.status_code == status_code
    if status_code == 413:
        assert response.json()["error"]["code"] == "payload_too_large"


def test_busy_pipeline_is_reported(client: TestClient, database: Database) -> None:
    with database.exclusive(_PIPELINE_LOCK) as acquired:
        assert acquired
        response = client.post(_URL, content=_CONTENT, headers=_NDJSON)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "pipeline_busy"


_Receive = Callable[[], Awaitable[Message]]
_LIMIT = len(_CONTENT) * 2


class _Body:
    """逐段交出請求內容；讀完後可選擇停住（緩慢的呼叫端）或離線（傳送中斷）。"""

    def __init__(self, *chunks: bytes, stall: bool = False, disconnect: bool = False) -> None:
        self._chunks = list(chunks)
        self._stall = stall
        self._disconnect = disconnect
        self.reads = 0
        self.stalled = asyncio.Event()
        self.resume = asyncio.Event()

    @property
    def unread(self) -> int:
        return len(self._chunks)

    async def __call__(self) -> Message:
        self.reads += 1
        if self._chunks:
            chunk = self._chunks.pop(0)
            more_body = bool(self._chunks) or self._stall or self._disconnect
            return {"type": "http.request", "body": chunk, "more_body": more_body}
        if self._disconnect:
            return {"type": "http.disconnect"}
        self.stalled.set()
        await self.resume.wait()
        return {"type": "http.request", "body": b"", "more_body": False}


async def _asgi_upload(
    client: TestClient,
    body: _Receive,
    content_length: str | None = None,
    content_type: str = "application/x-ndjson",
) -> tuple[int, str | None, bool]:
    """直接以 ASGI 送出請求，回傳狀態碼、錯誤代碼，以及開始回應時上傳名額是否仍被占用。"""
    headers = [(b"host", b"localhost"), (b"content-type", content_type.encode("ascii"))]
    if content_length is not None:
        headers.append((b"content-length", content_length.encode("ascii")))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": _URL,
        "raw_path": _URL.encode("ascii"),
        "root_path": "",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("localhost", 80),
    }
    sent: list[Message] = []
    held: list[bool] = []

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            held.append(ingest._UPLOAD_SLOT.locked())
        sent.append(message)

    await asyncio.wait_for(client.app(scope, body, send), timeout=10)
    payload = json.loads(b"".join(message.get("body", b"") for message in sent[1:]))
    code = payload.get("error", {}).get("code")
    return sent[0]["status"], code, held[0]


def _configure_upload(client: TestClient, *, limit: int = _LIMIT, timeout_s: float = 60) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    app.dependency_overrides[get_service_config] = lambda: ServiceConfig(
        ingest=IngestConfig(max_upload_bytes=limit, upload_timeout_s=timeout_s),
        stations=StationsConfig(heartbeat_stale_after_s=300),
        dashboard=DashboardConfig(trend_window_h=24),
        database=DatabaseConfig(max_connections=20, statement_timeout_s=30, lock_timeout_s=10),
    )


@pytest.mark.parametrize("busy", [False, True])
def test_declared_oversize_is_rejected_without_reading(client: TestClient, busy: bool) -> None:
    _configure_upload(client)
    body = _Body(_CONTENT)
    if busy:
        assert ingest._UPLOAD_SLOT.acquire(blocking=False)
    try:
        status, code, _ = asyncio.run(_asgi_upload(client, body, str(_LIMIT + 1)))
    finally:
        if busy:
            ingest._UPLOAD_SLOT.release()

    assert (status, code) == (413, "payload_too_large")
    assert body.reads == 0


def test_media_type_is_checked_before_the_declared_size(client: TestClient) -> None:
    _configure_upload(client)
    body = _Body(_CONTENT)

    status, code, _ = asyncio.run(
        _asgi_upload(client, body, str(_LIMIT + 1), content_type="text/plain")
    )

    assert (status, code) == (415, "unsupported_media_type")
    assert body.reads == 0


@pytest.mark.parametrize("declared", [None, str(_LIMIT), "abc", "-1", "9" * 5000])
def test_unusable_content_length_is_ignored(client: TestClient, declared: str | None) -> None:
    _configure_upload(client)

    status, _, _ = asyncio.run(_asgi_upload(client, _Body(_CONTENT), declared))

    assert status == 200


def test_parallel_upload_is_rejected_after_discarding_its_body(
    client: TestClient, database: Database
) -> None:
    _configure_upload(client)
    first = _Body(_CONTENT, stall=True)
    second = _Body(_CONTENT, b"x" * 10)

    async def scenario() -> tuple[tuple[int, str | None, bool], tuple[int, str | None, bool]]:
        running = asyncio.create_task(_asgi_upload(client, first))
        await asyncio.wait_for(first.stalled.wait(), timeout=10)
        rejected = await _asgi_upload(client, second)
        first.resume.set()
        return await running, rejected

    accepted, rejected = asyncio.run(scenario())

    assert rejected[:2] == (409, "pipeline_busy")
    # 回應前已讀完，代理伺服器才收得到這個錯誤
    assert second.unread == 0
    # 名額仍屬於第一個請求，遭拒的請求不可釋放它
    assert rejected[2] is True
    assert accepted[0] == 200
    assert database.fetch_all("SELECT COUNT(*) AS total FROM ingest_batches") == [{"total": 1}]


def test_discarding_a_rejected_body_stops_at_the_size_limit(client: TestClient) -> None:
    _configure_upload(client)
    body = _Body(b"x" * _LIMIT, b"x", b"never read")
    assert ingest._UPLOAD_SLOT.acquire(blocking=False)
    try:
        status, code, _ = asyncio.run(_asgi_upload(client, body))
    finally:
        ingest._UPLOAD_SLOT.release()

    assert (status, code) == (409, "pipeline_busy")
    assert body.unread == 1


def test_discarding_a_stalled_rejected_body_times_out(client: TestClient) -> None:
    _configure_upload(client, timeout_s=0.05)
    assert ingest._UPLOAD_SLOT.acquire(blocking=False)
    try:
        status, code, _ = asyncio.run(_asgi_upload(client, _Body(b"x", stall=True)))
    finally:
        ingest._UPLOAD_SLOT.release()

    assert (status, code) == (409, "pipeline_busy")


@pytest.mark.parametrize(
    ("chunks", "stall", "status_code", "code"),
    [
        ((_CONTENT,), False, 200, None),
        ((b"x" * _LIMIT, b"x"), False, 413, "payload_too_large"),
        ((b"not json\n",), False, 422, "invalid_batch"),
        ((_CONTENT,), True, 408, "upload_timeout"),
    ],
)
def test_upload_slot_is_free_before_the_response(
    client: TestClient,
    database: Database,
    chunks: tuple[bytes, ...],
    stall: bool,
    status_code: int,
    code: str | None,
) -> None:
    _configure_upload(client, timeout_s=0.05 if stall else 60)

    status, error_code, held = asyncio.run(_asgi_upload(client, _Body(*chunks, stall=stall)))

    assert (status, error_code) == (status_code, code)
    assert held is False
    if status_code != 200:
        assert set(table_counts(database).values()) == {0}
    _configure_upload(client)
    assert client.post(_URL, content=_CONTENT, headers=_NDJSON).status_code == 200


def test_upload_slot_is_free_after_parameter_validation_fails(client: TestClient) -> None:
    rejected = client.post(
        _URL, params={"source_name": "a" * 201}, content=_CONTENT, headers=_NDJSON
    )

    assert rejected.status_code == 422
    assert not ingest._UPLOAD_SLOT.locked()
    assert client.post(_URL, content=_CONTENT, headers=_NDJSON).status_code == 200


def test_ingest_lifts_the_statement_timeout_before_landing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[object] = []
    run_landing = ingest.run_landing

    def landing(*args: Any) -> Any:
        calls.append("landing")
        return run_landing(*args)

    monkeypatch.setattr(Database, "set_timeouts", lambda self, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(ingest, "run_landing", landing)

    assert client.post(_URL, content=_CONTENT, headers=_NDJSON).status_code == 200

    assert calls == [{"statement_s": 0}, "landing"]


def _assert_next_upload_succeeds(client: TestClient) -> None:
    assert not ingest._UPLOAD_SLOT.locked()
    assert client.post(_URL, content=_CONTENT, headers=_NDJSON).status_code == 200


def test_disconnect_during_the_body_imports_nothing(
    client: TestClient, database: Database, caplog: pytest.LogCaptureFixture
) -> None:
    # 已收到的部分本身是完整的一行，仍不可匯入
    body = _Body(_CONTENT, disconnect=True)

    # 例外若未被處理，直接呼叫 ASGI 時會從這裡拋出
    status, code, held = asyncio.run(_asgi_upload(client, body))

    assert (status, code, held) == (400, "upload_incomplete", False)
    assert set(table_counts(database).values()) == {0}
    assert not [record for record in caplog.records if record.exc_info]
    _assert_next_upload_succeeds(client)


def test_disconnect_while_discarding_a_rejected_body_is_quiet(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    assert ingest._UPLOAD_SLOT.acquire(blocking=False)
    try:
        status, code, held = asyncio.run(_asgi_upload(client, _Body(b"x", disconnect=True)))
    finally:
        ingest._UPLOAD_SLOT.release()

    # 名額屬於別的請求，遭拒者離線也不可釋放
    assert (status, code, held) == (409, "pipeline_busy", True)
    assert not [record for record in caplog.records if record.exc_info]
    _assert_next_upload_succeeds(client)


def test_cancelled_upload_frees_the_slot(client: TestClient, database: Database) -> None:
    body = _Body(_CONTENT, stall=True)

    async def scenario() -> None:
        running = asyncio.create_task(_asgi_upload(client, body))
        await asyncio.wait_for(body.stalled.wait(), timeout=10)
        assert ingest._UPLOAD_SLOT.locked()
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        # 須在事件迴圈仍在時檢查，不可依賴迴圈結束時的清理
        assert not ingest._UPLOAD_SLOT.locked()

    asyncio.run(scenario())

    assert set(table_counts(database).values()) == {0}
    _assert_next_upload_succeeds(client)


def test_unexpected_landing_failure_frees_the_slot(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object) -> None:
        assert ingest._UPLOAD_SLOT.locked()
        raise RuntimeError("synthetic failure")

    with monkeypatch.context() as patched:
        patched.setattr(ingest, "run_landing", fail)
        response = client.post(_URL, content=_CONTENT, headers=_NDJSON)

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    _assert_next_upload_succeeds(client)
