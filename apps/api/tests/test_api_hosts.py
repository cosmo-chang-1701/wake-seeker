"""Host 白名單：API 只回應認得的主機名稱。"""

import asyncio
import json
import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from api.hosts import DEFAULT_ALLOWED_HOSTS, HostGuardMiddleware
from api.main import create_app


@pytest.fixture(autouse=True)
def _no_extra_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    # 容器內執行測試時可能帶有使用者設定的值，需清掉才能驗證預設行為
    monkeypatch.delenv("EXTRA_ALLOWED_HOSTS", raising=False)


@pytest.fixture
def client() -> Iterator[TestClient]:
    test_client = TestClient(create_app(), base_url="http://localhost")
    try:
        yield test_client
    finally:
        test_client.close()


def _call_without_body(app: FastAPI, path: str, hosts: list[str]) -> tuple[int, Any]:
    """直接以 ASGI 呼叫：可指定零個或多個 Host，且應用程式一旦讀取請求內容即失敗。"""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"content-type", b"application/x-ndjson"),
            *((b"host", host.encode("latin-1")) for host in hosts),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }
    sent: list[Message] = []

    async def receive() -> Message:
        raise AssertionError("拒絕 Host 前不應讀取請求內容")

    async def send(message: Message) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return sent[0]["status"], json.loads(body)


def _assert_rejected(status_code: int, body: Any) -> None:
    assert status_code == 400
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == "host_not_allowed"


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "localhost:8080",
        "LOCALHOST",
        "LocalHost:5173",
        "127.0.0.1",
        "127.0.0.1:8000",
        "[::1]",
        "[::1]:8000",
    ],
)
def test_default_hosts_are_allowed(client: TestClient, host: str) -> None:
    assert client.get("/healthz", headers={"Host": host}).status_code == 200
    # 通過檢查後由路由層回應，未知路徑因此是 404 而非 400
    assert client.get("/api/unknown", headers={"Host": host}).status_code == 404


@pytest.mark.parametrize("path", ["/healthz", "/api/events", "/api/unknown"])
@pytest.mark.parametrize(
    "host",
    [
        "rebind.example",
        "localhost.evil.example",
        "evil.localhost",
        "127.0.0.1.evil.example:8080",
        "localhost@rebind.example",
        "localhost:8080@rebind.example",
        "localhost:abc",
        "[::1].rebind.example",
        "[::2]",
        "::1",
        "0.0.0.0:8000",
        "testserver",
        "",
    ],
)
def test_other_hosts_are_rejected_without_echo(
    client: TestClient, path: str, host: str
) -> None:
    response = client.get(path, headers={"Host": host})

    _assert_rejected(response.status_code, response.json())
    if host:
        assert host not in response.text


@pytest.mark.parametrize("path", ["/healthz", "/api/ingest/batch"])
@pytest.mark.parametrize(
    "hosts",
    [[], ["rebind.example"], ["localhost", "rebind.example"], ["rebind.example", "localhost"]],
    ids=["missing", "unknown", "duplicate-last", "duplicate-first"],
)
def test_rejection_happens_before_the_body_is_read(path: str, hosts: list[str]) -> None:
    _assert_rejected(*_call_without_body(create_app(), path, hosts))


def _run_guard(scope_type: str, hosts: list[str]) -> tuple[list[str], list[Message]]:
    """以替身應用程式包住 middleware，回傳放行到內層的連線類型與 middleware 送出的訊息。"""
    reached: list[str] = []
    sent: list[Message] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append(scope["type"])

    async def receive() -> Message:
        raise AssertionError("檢查 Host 不應讀取任何訊息")

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": scope_type}
    if scope_type != "lifespan":
        scope["headers"] = [(b"host", host.encode("latin-1")) for host in hosts]
    asyncio.run(HostGuardMiddleware(inner, DEFAULT_ALLOWED_HOSTS)(scope, receive, send))
    return reached, sent


@pytest.mark.parametrize("hosts", [[], ["rebind.example"], ["localhost", "rebind.example"]])
def test_disallowed_websocket_is_closed(hosts: list[str]) -> None:
    assert _run_guard("websocket", hosts) == ([], [{"type": "websocket.close", "code": 1008}])


@pytest.mark.parametrize(
    ("scope_type", "hosts"), [("websocket", ["localhost:8000"]), ("lifespan", [])]
)
def test_allowed_websocket_and_lifespan_reach_the_app(
    scope_type: str, hosts: list[str]
) -> None:
    assert _run_guard(scope_type, hosts) == ([scope_type], [])


def _hostname_of_length(last_label_length: int) -> str:
    # 三個 63 字元的標籤加三個句點共 192 字元，再接最後一個標籤
    return ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * last_label_length])


@pytest.mark.parametrize(
    "value", ["a" * 63, f"{'a' * 63}.example", _hostname_of_length(61)], ids=["63", "fqdn", "253"]
)
def test_hostname_at_the_length_limit_is_accepted(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("EXTRA_ALLOWED_HOSTS", value)
    client = TestClient(create_app(), base_url="http://localhost")

    assert client.get("/healthz", headers={"Host": value}).status_code == 200


@pytest.mark.parametrize(
    "value",
    ["a" * 64, f"example.{'a' * 64}", _hostname_of_length(62)],
    ids=["label-64", "later-label-64", "254"],
)
def test_overlong_hostname_stops_startup(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    assert len(_hostname_of_length(62)) == 254
    monkeypatch.setenv("EXTRA_ALLOWED_HOSTS", value)

    with pytest.raises(ValueError, match="EXTRA_ALLOWED_HOSTS"):
        create_app()


@pytest.mark.parametrize(
    ("value", "canonical"),
    [
        ("[0:0:0:0:0:0:0:1]", "[::1]"),
        ("[2001:db8:0::1]", "[2001:db8::1]"),
        ("[2001:0DB8::0001]", "[2001:db8::1]"),
        ("[::ffff:192.0.2.1]", "[::ffff:c000:201]"),
    ],
)
def test_non_canonical_ipv6_stops_startup_and_names_the_canonical_form(
    monkeypatch: pytest.MonkeyPatch, value: str, canonical: str
) -> None:
    monkeypatch.setenv("EXTRA_ALLOWED_HOSTS", value)

    with pytest.raises(ValueError, match=re.escape(f"標準寫法 {canonical}")):
        create_app()


def test_ipv4_mapped_address_is_accepted_in_the_browser_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EXTRA_ALLOWED_HOSTS", "[::ffff:c000:201]")
    client = TestClient(create_app(), base_url="http://localhost")

    response = client.get("/healthz", headers={"Host": "[::ffff:c000:201]:8080"})
    assert response.status_code == 200


@pytest.mark.parametrize(
    "value",
    [
        "192.0.2",
        "192.0.2.010",
        "192.0.2.256",
        "192.0.2.10.5",
        "2130706433",
        "harbor.123",
    ],
)
def test_numeric_last_label_requires_a_canonical_ipv4(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("EXTRA_ALLOWED_HOSTS", value)

    with pytest.raises(ValueError, match="標準寫法的 IPv4"):
        create_app()


@pytest.mark.parametrize("value", ["10.0.0.1", "123.example", "harbor-1", "host.v2"])
def test_canonical_ipv4_and_names_with_digits_are_accepted(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("EXTRA_ALLOWED_HOSTS", value)
    client = TestClient(create_app(), base_url="http://localhost")

    assert client.get("/healthz", headers={"Host": value}).status_code == 200


def test_extra_hosts_are_added_to_the_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "EXTRA_ALLOWED_HOSTS", "  Harbor-01.example   192.0.2.10 [2001:DB8::1] "
    )
    client = TestClient(create_app(), base_url="http://localhost")

    for host in (
        "harbor-01.example",
        "HARBOR-01.EXAMPLE:8080",
        "192.0.2.10",
        "192.0.2.10:8080",
        "[2001:db8::1]",
        "[2001:db8::1]:8080",
        "localhost",
    ):
        assert client.get("/healthz", headers={"Host": host}).status_code == 200, host
    for host in ("other.example", "sub.harbor-01.example", "192.0.2.11", "[2001:db8::2]"):
        assert client.get("/healthz", headers={"Host": host}).status_code == 400, host


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_extra_hosts_allow_only_the_defaults(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("EXTRA_ALLOWED_HOSTS", value)
    client = TestClient(create_app(), base_url="http://localhost")

    assert client.get("/healthz").status_code == 200
    assert client.get("/healthz", headers={"Host": "rebind.example"}).status_code == 400


@pytest.mark.parametrize(
    "value",
    [
        "*",
        "*.harbor.example",
        ".harbor.example",
        "harbor.*",
        "~^.*$",
        "harbor.example;",
        "harbor.example,other.example",
        "http://harbor.example",
        "harbor.example/path",
        "harbor.example:8080",
        "harbor..example",
        "-harbor.example",
        "$host",
        "{",
        "_",
        "::1",
        "[harbor.example]",
        "[192.0.2.10]",
        "[fe80::1%eth0]",
        "[::1]:8080",
        "valid.example *",
    ],
)
def test_invalid_extra_host_stops_startup(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("EXTRA_ALLOWED_HOSTS", value)

    with pytest.raises(ValueError, match="EXTRA_ALLOWED_HOSTS"):
        create_app()
