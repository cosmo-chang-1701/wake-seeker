"""真實 AIS 資料來源轉接器單元與零網路模擬測試。"""

from __future__ import annotations

import gzip
import io
import json
import urllib.error
import urllib.parse
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from email.message import Message
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from api.ais_sources import (
    AisRecord,
    AisSourceRouter,
    AreaQuery,
    BARENTSWATCH_ATTRIBUTION,
    BARENTSWATCH_CLIENT_ID_ENV,
    BARENTSWATCH_CLIENT_SECRET_ENV,
    BARENTSWATCH_COMBINED_URL,
    BARENTSWATCH_TOKEN_URL,
    BarentsWatchAdapter,
    DIGITRAFFIC_ATTRIBUTION,
    DIGITRAFFIC_LOCATIONS_URL,
    DIGITRAFFIC_VESSELS_URL,
    DigitrafficAdapter,
    HttpRequest,
    HttpResponse,
    MAX_DECOMPRESSED_BYTES,
    MAX_RETRY_AFTER_SEC,
    MAX_TOKEN_TTL_S,
    OPEN_WATERS_VESSELS_URL,
    OpenWatersAdapter,
    RouterConfig,
    SOURCE_CATALOG,
    SourceAdapter,
    UrllibHttpTransport,
    build_default_registry,
    evaluate_record_staleness,
    get_region,
    parse_epoch_ms_utc,
    parse_iso_utc,
    parse_optional_float,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "ais_sources"
NOW = datetime(2027, 1, 2, 8, 0, 0, tzinfo=timezone.utc)


class FakeTransport:
    """記錄所有 HTTP 請求並以預設處理器回傳假回應（完全零網路）。"""

    def __init__(self, handler: Callable[[HttpRequest], HttpResponse]) -> None:
        self._handler = handler
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return self._handler(request)


def _json_response(
    payload: object,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> HttpResponse:
    return HttpResponse(
        status_code=status_code,
        headers=headers or {"Content-Type": "application/json"},
        body=json.dumps(payload).encode("utf-8"),
    )


def _load_fixture_bytes(filename: str) -> bytes:
    return (FIXTURE_DIR / filename).read_bytes()


def test_ais_record_allows_none_sog_cog_and_rejects_invalid() -> None:
    record = AisRecord(
        mmsi="999100001",
        position_at=NOW,
        received_at=NOW,
        lat=24.0,
        lon=120.0,
        sog=None,
        cog=None,
        ship_type="70",
        name=None,
        source="open_waters",
        station="ST-TEST-01",
    )
    assert record.sog is None
    assert record.cog is None

    with pytest.raises(ValueError, match="sog"):
        AisRecord(
            mmsi="999100001",
            position_at=NOW,
            received_at=NOW,
            lat=24.0,
            lon=120.0,
            sog=float("nan"),
            cog=0.0,
            ship_type=None,
            name=None,
            source="open_waters",
            station=None,
        )
    with pytest.raises(ValueError, match="cog"):
        AisRecord(
            mmsi="999100001",
            position_at=NOW,
            received_at=NOW,
            lat=24.0,
            lon=120.0,
            sog=0.0,
            cog=True,  # type: ignore[arg-type]
            ship_type=None,
            name=None,
            source="open_waters",
            station=None,
        )


def test_http_response_retry_after_and_parsing_helpers() -> None:
    assert HttpResponse(429, {"Retry-After": "120"}, b"").retry_after_sec(NOW) == 120
    assert HttpResponse(429, {"retry-after": "-5"}, b"").retry_after_sec(NOW) == 0
    assert HttpResponse(429, {"Retry-After": "invalid"}, b"").retry_after_sec(NOW) is None
    assert HttpResponse(429, {}, b"").retry_after_sec(NOW) is None

    future_http_date = format_datetime(NOW + timedelta(seconds=90), usegmt=True)
    assert (
        HttpResponse(429, {"Retry-After": future_http_date}, b"").retry_after_sec(NOW)
        == 90
    )
    past_http_date = format_datetime(NOW - timedelta(seconds=30), usegmt=True)
    assert (
        HttpResponse(429, {"Retry-After": past_http_date}, b"").retry_after_sec(NOW)
        == 0
    )

    assert parse_iso_utc("2027-01-02T08:00:00Z") == NOW
    assert parse_iso_utc("2027-01-02T10:00:00+02:00") == NOW
    assert parse_iso_utc("2027-01-02T08:00:00") is None
    assert parse_epoch_ms_utc(True) is None
    assert parse_epoch_ms_utc(1798876680000) == datetime(
        2027, 1, 2, 7, 58, 0, tzinfo=timezone.utc
    )
    assert parse_optional_float(True) is None
    assert parse_optional_float(float("inf")) is None
    assert parse_optional_float(0.0) == 0.0


def test_urllib_transport_decompresses_gzip_and_returns_http_error() -> None:
    payload = b'{"ok":true}'
    gz_body = gzip.compress(payload)

    class _FakeUrlopenResp:
        status = 200
        headers = {"Content-Encoding": "gzip", "Content-Type": "application/json"}

        def read(self) -> bytes:
            return gz_body

        def __enter__(self) -> _FakeUrlopenResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    transport = UrllibHttpTransport()
    req = HttpRequest(
        method="GET",
        url=DIGITRAFFIC_LOCATIONS_URL,
        headers={"Accept-Encoding": "gzip", "Digitraffic-User": "Test/1.0"},
    )
    with patch("urllib.request.urlopen", return_value=_FakeUrlopenResp()):
        resp = transport.send(req)
    assert resp.status_code == 200
    assert resp.body == payload

    err_headers = Message()
    err_headers["Retry-After"] = "45"
    err_headers["Content-Encoding"] = "gzip"
    http_err = urllib.error.HTTPError(
        url=DIGITRAFFIC_LOCATIONS_URL,
        code=429,
        msg="Too Many Requests",
        hdrs=err_headers,
        fp=io.BytesIO(gzip.compress(b'{"error":"rate_limit"}')),
    )
    with patch("urllib.request.urlopen", side_effect=http_err):
        err_resp = transport.send(req)
    assert err_resp.status_code == 429
    assert err_resp.retry_after_sec(NOW) == 45
    assert err_resp.body == b'{"error":"rate_limit"}'


def test_digitraffic_adapter_headers_filter_join_and_unmatched() -> None:
    locations_bytes = _load_fixture_bytes("digitraffic_locations.json")
    vessels_bytes = _load_fixture_bytes("digitraffic_vessels.json")

    def _handler(request: HttpRequest) -> HttpResponse:
        if request.url == DIGITRAFFIC_LOCATIONS_URL:
            return HttpResponse(200, {"Content-Type": "application/geo+json"}, locations_bytes)
        if request.url == DIGITRAFFIC_VESSELS_URL:
            return HttpResponse(200, {"Content-Type": "application/json"}, vessels_bytes)
        raise AssertionError(f"Unexpected URL: {request.url}")

    transport = FakeTransport(_handler)
    adapter = DigitrafficAdapter(transport=transport, user_agent="TestSuite/1.0")
    assert isinstance(adapter, SourceAdapter)

    gulf = AreaQuery(bbox=get_region("gulf_of_finland").bbox)
    batch = adapter.fetch(gulf, now=NOW)
    assert len(transport.requests) == 2
    assert "bbox=" not in transport.requests[0].url
    assert transport.requests[0].headers["Accept-Encoding"] == "gzip"
    assert transport.requests[0].headers["Digitraffic-User"] == "TestSuite/1.0"
    assert batch.metadata.http_status == 200
    assert batch.metadata.attribution == DIGITRAFFIC_ATTRIBUTION
    assert "CC BY 4.0" in batch.metadata.attribution

    # 999200003 位於芬蘭灣邊界框外，客戶端過濾應排除
    assert [r.mmsi for r in batch.records] == ["999200001", "999200002"]
    first = batch.records[0]
    assert first.lat == pytest.approx(60.12)
    assert first.lon == pytest.approx(24.95)
    assert first.position_at == datetime(2027, 1, 2, 7, 58, 0, tzinfo=timezone.utc)
    assert first.name == "TEST-VESSEL-01"
    assert first.ship_type == "70"
    assert first.source == "digitraffic"

    # 擴大至整個波羅的海範圍時，999200003 無對應 /vessels 靜態資料仍保留且欄位為 None
    wide = AreaQuery.from_bbox(58.0, 19.0, 66.5, 31.0)
    wide_batch = adapter.fetch(wide, now=NOW)
    by_mmsi = {r.mmsi: r for r in wide_batch.records}
    assert set(by_mmsi) == {"999200001", "999200002", "999200003"}
    assert by_mmsi["999200003"].name is None
    assert by_mmsi["999200003"].ship_type is None


def test_digitraffic_adapter_handles_429_and_vessels_5xx_gracefully() -> None:
    rate_limited_transport = FakeTransport(
        lambda req: HttpResponse(429, {"Retry-After": "30"}, b"")
    )
    adapter_rl = DigitrafficAdapter(transport=rate_limited_transport)
    rl_batch = adapter_rl.fetch(AreaQuery(bbox=get_region("gulf_of_finland").bbox), now=NOW)
    assert rl_batch.records == ()
    assert rl_batch.metadata.http_status == 429
    assert rl_batch.metadata.retry_after_sec == 30
    assert len(rate_limited_transport.requests) == 1

    locations_bytes = _load_fixture_bytes("digitraffic_locations.json")

    def _vessels_500(request: HttpRequest) -> HttpResponse:
        if request.url == DIGITRAFFIC_LOCATIONS_URL:
            return HttpResponse(200, {"Content-Type": "application/geo+json"}, locations_bytes)
        return HttpResponse(503, {}, b"unavailable")

    degraded = DigitrafficAdapter(transport=FakeTransport(_vessels_500))
    batch = degraded.fetch(AreaQuery(bbox=get_region("gulf_of_finland").bbox), now=NOW)
    assert len(batch.records) == 2
    assert all(r.name is None and r.ship_type is None for r in batch.records)


def test_open_waters_geojson_position_at_strict_and_nullable_kinematics() -> None:
    geojson_bytes = _load_fixture_bytes("open_waters_geojson.json")
    transport = FakeTransport(
        lambda req: HttpResponse(200, {"Content-Type": "application/geo+json"}, geojson_bytes)
    )
    adapter = OpenWatersAdapter(transport=transport, user_agent="TestOW/1.0")
    assert isinstance(adapter, SourceAdapter)

    area = AreaQuery(bbox=get_region("taiwan_strait").bbox)
    batch = adapter.fetch(area, now=NOW)

    assert len(transport.requests) == 1
    req = transport.requests[0]
    assert req.url == f"{OPEN_WATERS_VESSELS_URL}?bbox=21.0,118.0,26.0,123.0"
    assert req.headers["User-Agent"] == "TestOW/1.0"
    assert batch.metadata.truncated is True
    assert batch.metadata.http_status == 200
    assert (
        batch.metadata.attribution
        == "Open Waters AIS (https://openwaters.io/ais/). AISHub (https://www.aishub.net)"
    )

    # 999300004 缺少 position_at，必須略過（絕不拿 seen 頂替）
    by_mmsi = {r.mmsi: r for r in batch.records}
    assert set(by_mmsi) == {"999300001", "999300002", "999300003"}
    assert by_mmsi["999300001"].sog == pytest.approx(12.4)
    assert by_mmsi["999300001"].cog == pytest.approx(185.0)
    assert by_mmsi["999300001"].ship_type == "70"
    assert by_mmsi["999300001"].name == "TEST-VESSEL-01"
    assert by_mmsi["999300001"].station == "ST-TEST-01"

    # 999300002 省略 sog/cog，必須保持 None 而不偽造 0.0
    assert by_mmsi["999300002"].sog is None
    assert by_mmsi["999300002"].cog is None
    assert by_mmsi["999300002"].name is None

    # 999300003 的 seen 很新但 position_at 已逾 3 小時，時效判斷必須為 expired
    staleness = evaluate_record_staleness(by_mmsi["999300003"].position_at, now=NOW)
    assert staleness.level == "expired"
    assert staleness.age_s == pytest.approx(10800.0)


def test_open_waters_polling_guardrail_429_backoff_and_antimeridian() -> None:
    geojson_bytes = _load_fixture_bytes("open_waters_geojson.json")
    transport = FakeTransport(
        lambda req: HttpResponse(200, {"Content-Type": "application/geo+json"}, geojson_bytes)
    )
    adapter = OpenWatersAdapter(transport=transport, min_poll_interval_s=60.0)
    area = AreaQuery(bbox=get_region("taiwan_strait").bbox)

    first = adapter.fetch(area, now=NOW)
    assert first.metadata.http_status == 200
    assert len(transport.requests) == 1

    # 30 秒後再次呼叫必須被節流攔截，不發出任何網路請求
    too_soon = adapter.fetch(area, now=NOW + timedelta(seconds=30))
    assert too_soon.records == ()
    assert too_soon.metadata.http_status == 429
    assert too_soon.metadata.retry_after_sec == 30
    assert len(transport.requests) == 1

    # 429 Retry-After 退避測試（90 秒退避 > 60 秒預設間隔）
    rl_transport = FakeTransport(
        lambda req: HttpResponse(429, {"Retry-After": "90"}, b"")
    )
    rl_adapter = OpenWatersAdapter(transport=rl_transport, min_poll_interval_s=60.0)
    rl_first = rl_adapter.fetch(area, now=NOW)
    assert rl_first.metadata.http_status == 429
    assert rl_first.metadata.retry_after_sec == 90
    assert len(rl_transport.requests) == 1

    rl_blocked = rl_adapter.fetch(area, now=NOW + timedelta(seconds=70))
    assert rl_blocked.records == ()
    assert rl_blocked.metadata.http_status == 429
    assert rl_blocked.metadata.retry_after_sec == 20
    assert len(rl_transport.requests) == 1

    # 跨國際換日線查詢應拆成兩段、合併去重並聯集 truncated
    def _split_handler(request: HttpRequest) -> HttpResponse:
        if request.url.endswith("?bbox=-2.0,170.0,2.0,180.0"):
            return _json_response(
                {
                    "type": "FeatureCollection",
                    "truncated": False,
                    "attribution": {"b": "Source B"},
                    "features": [
                        {
                            "id": 999300101,
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [175.0, 0.5]},
                            "properties": {
                                "mmsi": 999300101,
                                "kind": "vessel",
                                "seen": "2027-01-02T07:59:00Z",
                                "position_at": "2027-01-02T07:58:00Z",
                                "source": "b:1",
                                "station": "S1",
                                "msg_type": 1,
                            },
                        }
                    ],
                }
            )
        return _json_response(
            {
                "type": "FeatureCollection",
                "truncated": True,
                "attribution": {"a": "Source A"},
                "features": [
                    {
                        "id": 999300101,
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [175.0, 0.5]},
                        "properties": {
                            "mmsi": 999300101,
                            "kind": "vessel",
                            "seen": "2027-01-02T07:59:00Z",
                            "position_at": "2027-01-02T07:58:00Z",
                            "source": "a:1",
                            "station": "S2",
                            "msg_type": 1,
                        },
                    },
                    {
                        "id": 999300102,
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [-175.0, 0.5]},
                        "properties": {
                            "mmsi": 999300102,
                            "kind": "vessel",
                            "seen": "2027-01-02T07:59:00Z",
                            "position_at": "2027-01-02T07:57:00Z",
                            "source": "a:1",
                            "station": "S2",
                            "msg_type": 1,
                        },
                    },
                ],
            }
        )

    split_transport = FakeTransport(_split_handler)
    split_adapter = OpenWatersAdapter(transport=split_transport, min_poll_interval_s=0.0)
    split_batch = split_adapter.fetch(AreaQuery.from_bbox(-2.0, 170.0, 2.0, -170.0), now=NOW)
    assert len(split_transport.requests) == 2
    assert split_batch.metadata.truncated is True
    assert [r.mmsi for r in split_batch.records] == ["999300101", "999300102"]
    assert split_batch.metadata.attribution == "Source B | Source A"


def test_barentswatch_missing_env_skips_gracefully(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(BARENTSWATCH_CLIENT_ID_ENV, raising=False)
    monkeypatch.delenv(BARENTSWATCH_CLIENT_SECRET_ENV, raising=False)
    transport = FakeTransport(
        lambda req: (_ for _ in ()).throw(AssertionError("should not call transport"))
    )
    adapter = BarentsWatchAdapter.from_env(transport=transport)
    assert isinstance(adapter, SourceAdapter)
    assert adapter.is_configured is False

    batch = adapter.fetch(AreaQuery(bbox=get_region("norway_coast").bbox), now=NOW)
    assert batch.records == ()
    assert batch.metadata.http_status == 503
    assert batch.metadata.attribution == BARENTSWATCH_ATTRIBUTION
    assert transport.requests == []


def test_barentswatch_oauth_cache_refresh_polygon_and_secret_safety() -> None:
    combined_bytes = _load_fixture_bytes("barentswatch_combined.json")
    token_calls = 0
    secret_value = "synthetic-test-secret-never-leak"

    def _handler(request: HttpRequest) -> HttpResponse:
        nonlocal token_calls
        if request.url == BARENTSWATCH_TOKEN_URL:
            token_calls += 1
            assert request.body is not None
            form = urllib.parse.parse_qs(request.body.decode("utf-8"))
            assert form["grant_type"] == ["client_credentials"]
            assert form["scope"] == ["ais"]
            assert form["client_id"] == ["synthetic-client-id"]
            assert form["client_secret"] == [secret_value]
            return _json_response(
                {
                    "access_token": f"fake-bearer-token-{token_calls}",
                    "expires_in": 120,
                    "token_type": "Bearer",
                    "scope": "ais",
                }
            )
        if request.url == BARENTSWATCH_COMBINED_URL:
            assert request.headers["Authorization"] == f"Bearer fake-bearer-token-{token_calls}"
            return HttpResponse(200, {"Content-Type": "application/json"}, combined_bytes)
        raise AssertionError(f"Unexpected URL: {request.url}")

    transport = FakeTransport(_handler)
    adapter = BarentsWatchAdapter(
        client_id="synthetic-client-id",
        client_secret=secret_value,
        transport=transport,
        token_refresh_margin_s=60.0,
    )
    assert adapter.is_configured is True
    assert secret_value not in repr(adapter)

    area = AreaQuery(bbox=get_region("norway_coast").bbox)
    batch1 = adapter.fetch(area, now=NOW)
    assert token_calls == 1
    assert batch1.metadata.http_status == 200
    assert "NLOD" in batch1.metadata.attribution
    assert secret_value not in batch1.metadata.attribution
    assert "fake-bearer-token" not in batch1.metadata.attribution

    # 驗證 GeoJSON Polygon body 為閉合 [lon, lat] 環
    data_req = transport.requests[1]
    assert data_req.body is not None
    geo_body = json.loads(data_req.body.decode("utf-8"))
    ring = geo_body["geometry"]["coordinates"][0]
    assert geo_body["geometry"]["type"] == "Polygon"
    assert len(ring) == 5
    assert ring[0] == ring[-1]
    assert ring[0] == [4.0, 57.5]

    assert [r.mmsi for r in batch1.records] == ["999400001", "999400002"]
    assert batch1.records[0].sog == pytest.approx(10.5)
    assert batch1.records[0].cog == pytest.approx(340.2)
    assert batch1.records[0].name == "TEST-VESSEL-01"
    assert batch1.records[1].sog is None
    assert batch1.records[1].cog is None
    assert batch1.records[1].name is None

    # 59 秒後仍在快取有效視窗內，不應重換 token
    adapter.fetch(area, now=NOW + timedelta(seconds=59))
    assert token_calls == 1

    # 60 秒後進入 refresh margin，應主動重換 token
    adapter.fetch(area, now=NOW + timedelta(seconds=60))
    assert token_calls == 2


def test_barentswatch_token_and_data_429_never_leak_secret() -> None:
    secret_value = "another-synthetic-secret"
    rl_token_adapter = BarentsWatchAdapter(
        client_id="synthetic-id",
        client_secret=secret_value,
        transport=FakeTransport(
            lambda req: HttpResponse(
                429,
                {"Retry-After": "120"},
                f"rate limit {secret_value}".encode("utf-8"),
            )
        ),
    )
    batch = rl_token_adapter.fetch(AreaQuery(bbox=get_region("norway_coast").bbox), now=NOW)
    assert batch.records == ()
    assert batch.metadata.http_status == 429
    assert batch.metadata.retry_after_sec == 120
    assert secret_value not in batch.metadata.attribution

    def _data_429(request: HttpRequest) -> HttpResponse:
        if request.url == BARENTSWATCH_TOKEN_URL:
            return _json_response({"access_token": "tok-1", "expires_in": 3600})
        return HttpResponse(429, {"Retry-After": "55"}, b"")

    rl_data_adapter = BarentsWatchAdapter(
        client_id="synthetic-id",
        client_secret=secret_value,
        transport=FakeTransport(_data_429),
    )
    batch_data_429 = rl_data_adapter.fetch(
        AreaQuery(bbox=get_region("norway_coast").bbox), now=NOW
    )
    assert batch_data_429.metadata.http_status == 429
    assert batch_data_429.metadata.retry_after_sec == 55


def test_catalog_and_default_registry_exclude_placeholders_and_synthetic() -> None:
    by_name = {entry.source_name: entry for entry in SOURCE_CATALOG}
    assert by_name["digitraffic"].implemented is True
    assert by_name["barentswatch"].implemented is True
    assert by_name["open_waters"].implemented is True
    for placeholder in ("aishub", "global_fishing_watch", "satellite_ais"):
        assert placeholder in by_name
        assert by_name[placeholder].implemented is False
        assert by_name[placeholder].declaration is None

    registry = build_default_registry()
    registered_names = {decl.source_name for decl in registry.declarations()}
    assert registered_names == {"digitraffic", "barentswatch", "open_waters"}
    assert "synthetic" not in registered_names


def test_router_integration_smoke_with_mocked_real_adapters() -> None:
    locations_bytes = _load_fixture_bytes("digitraffic_locations.json")
    vessels_bytes = _load_fixture_bytes("digitraffic_vessels.json")
    open_waters_bytes = _load_fixture_bytes("open_waters_geojson.json")

    def _digi_handler(request: HttpRequest) -> HttpResponse:
        if request.url == DIGITRAFFIC_LOCATIONS_URL:
            return HttpResponse(200, {"Content-Type": "application/geo+json"}, locations_bytes)
        return HttpResponse(200, {"Content-Type": "application/json"}, vessels_bytes)

    registry = build_default_registry()
    router = AisSourceRouter(
        adapters={
            "digitraffic": DigitrafficAdapter(transport=FakeTransport(_digi_handler)),
            "open_waters": OpenWatersAdapter(
                transport=FakeTransport(
                    lambda req: HttpResponse(
                        200, {"Content-Type": "application/geo+json"}, open_waters_bytes
                    )
                )
            ),
            "barentswatch": BarentsWatchAdapter(transport=FakeTransport(
                lambda req: (_ for _ in ()).throw(AssertionError("should be skipped"))
            )),
        },
        registry=registry,
        config=RouterConfig(use_synthetic=False),
    )

    gulf_result = router.fetch(
        AreaQuery(bbox=get_region("gulf_of_finland").bbox),
        now=NOW,
        region_key="gulf_of_finland",
    )
    assert gulf_result.is_synthetic is False
    assert gulf_result.active_source == "digitraffic"
    assert len(gulf_result.batch.records) == 2

    # 挪威西岸海域僅由 BarentsWatch 與 Open Waters 覆蓋；BarentsWatch 未設定憑證（503），應降級至 open_waters
    norway_west_result = router.fetch(
        AreaQuery.from_bbox(58.0, 4.0, 63.0, 10.0),
        now=NOW,
        region_key="norway_west",
    )
    assert norway_west_result.is_synthetic is False
    assert norway_west_result.active_source == "open_waters"
    assert "barentswatch" in norway_west_result.failed_sources
    assert (
        norway_west_result.failed_sources["barentswatch"]
        and "http_error" in norway_west_result.failed_sources["barentswatch"]
    )


def test_urllib_transport_hardening_limits_encoding_and_scheme() -> None:
    transport = UrllibHttpTransport(max_decompressed_bytes=16)

    # 非 http(s) 協定必須直接拒絕，不呼叫 urlopen
    with patch("urllib.request.urlopen") as mock_urlopen:
        for bad_url in ("file:///etc/passwd", "ftp://example.com/data"):
            with pytest.raises(ValueError, match="unsupported URL scheme"):
                transport.send(HttpRequest(method="GET", url=bad_url, headers={}))
        mock_urlopen.assert_not_called()

    # 壓縮炸彈超過上限必須於正常路徑拋出 ValueError
    oversized_gz = gzip.compress(b"A" * 32)

    class _FakeResp:
        def __init__(self, body: bytes, encoding: str) -> None:
            self.status = 200
            self.headers = {"Content-Encoding": encoding}
            self._body = body

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    req = HttpRequest(method="GET", url=DIGITRAFFIC_LOCATIONS_URL, headers={})
    with patch("urllib.request.urlopen", return_value=_FakeResp(oversized_gz, "gzip")):
        with pytest.raises(ValueError, match="exceeds 16 bytes"):
            transport.send(req)

    # Content-Encoding 須嚴格比對逗號分隔詞元：mygzip 不解壓、x-gzip 需解壓
    raw_non_gzip = b'{"raw":true}'
    with patch("urllib.request.urlopen", return_value=_FakeResp(raw_non_gzip, "mygzip")):
        assert transport.send(req).body == raw_non_gzip

    small_gz = gzip.compress(b'{"x":1}')
    with patch(
        "urllib.request.urlopen", return_value=_FakeResp(small_gz, "br, x-gzip")
    ):
        assert transport.send(req).body == b'{"x":1}'

    # HTTPError 本文畸形或解壓超限時仍需關閉回應並保留 429 + Retry-After
    err_headers = Message()
    err_headers["Retry-After"] = "75"
    err_headers["Content-Encoding"] = "gzip"
    closed_flags: list[str] = []

    def _make_error(body: bytes, tag: str) -> urllib.error.HTTPError:
        err = urllib.error.HTTPError(
            url=DIGITRAFFIC_LOCATIONS_URL,
            code=429,
            msg="Too Many Requests",
            hdrs=err_headers,
            fp=io.BytesIO(body),
        )
        orig_close = err.close

        def _tracked_close() -> None:
            closed_flags.append(tag)
            orig_close()

        err.close = _tracked_close  # type: ignore[method-assign]
        return err

    with patch("urllib.request.urlopen", side_effect=_make_error(b"not-valid-gzip", "malformed")):
        malformed_resp = transport.send(req)
    assert malformed_resp.status_code == 429
    assert malformed_resp.retry_after_sec(NOW) == 75
    assert malformed_resp.body == b"not-valid-gzip"

    with patch("urllib.request.urlopen", side_effect=_make_error(oversized_gz, "oversized")):
        overflow_resp = transport.send(req)
    assert overflow_resp.status_code == 429
    assert overflow_resp.retry_after_sec(NOW) == 75
    assert overflow_resp.body == b""
    assert closed_flags == ["malformed", "oversized"]

    assert MAX_DECOMPRESSED_BYTES == 64 * 1024 * 1024


def test_digitraffic_vessels_429_and_top_level_mmsi_fallback() -> None:
    top_level_mmsi_locations = {
        "type": "FeatureCollection",
        "features": [
            {
                "mmsi": 999200099,
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [24.95, 60.12]},
                "properties": {
                    "sog": 7.5,
                    "cog": 120.0,
                    "timestampExternal": 1798876680000,
                },
            }
        ],
    }

    def _vessels_429(request: HttpRequest) -> HttpResponse:
        if request.url == DIGITRAFFIC_LOCATIONS_URL:
            return _json_response(top_level_mmsi_locations)
        return HttpResponse(429, {"Retry-After": "42"}, b"")

    adapter_rl = DigitrafficAdapter(transport=FakeTransport(_vessels_429))
    gulf = AreaQuery(bbox=get_region("gulf_of_finland").bbox)
    rl_batch = adapter_rl.fetch(gulf, now=NOW)
    assert rl_batch.records == ()
    assert rl_batch.metadata.http_status == 429
    assert rl_batch.metadata.retry_after_sec == 42

    def _vessels_ok(request: HttpRequest) -> HttpResponse:
        if request.url == DIGITRAFFIC_LOCATIONS_URL:
            return _json_response(top_level_mmsi_locations)
        return _json_response([{"mmsi": 999200099, "name": "TEST-TOP-MMSI", "shipType": 70}])

    adapter_ok = DigitrafficAdapter(transport=FakeTransport(_vessels_ok))
    ok_batch = adapter_ok.fetch(gulf, now=NOW)
    assert len(ok_batch.records) == 1
    assert ok_batch.records[0].mmsi == "999200099"
    assert ok_batch.records[0].name == "TEST-TOP-MMSI"
    assert ok_batch.records[0].ship_type == "70"


def test_barentswatch_401_clears_token_and_antimeridian_split() -> None:
    token_calls = 0
    data_calls = 0
    seen_polygons: list[list[list[float]]] = []

    def _handler(request: HttpRequest) -> HttpResponse:
        nonlocal token_calls, data_calls
        if request.url == BARENTSWATCH_TOKEN_URL:
            token_calls += 1
            return _json_response(
                {"access_token": f"tok-{token_calls}", "expires_in": 3600}
            )
        if request.url == BARENTSWATCH_COMBINED_URL:
            data_calls += 1
            assert request.body is not None
            body = json.loads(request.body.decode("utf-8"))
            ring = body["geometry"]["coordinates"][0]
            seen_polygons.append(ring)
            if data_calls == 1:
                return HttpResponse(401, {}, b"unauthorized")
            if ring[0][0] >= 170.0:
                return _json_response(
                    [
                        {
                            "mmsi": 999400101,
                            "msgtime": "2027-01-02T07:58:00Z",
                            "latitude": 0.5,
                            "longitude": 175.0,
                            "speedOverGround": 8.0,
                            "courseOverGround": 90.0,
                            "shipType": 70,
                            "name": "TEST-WEST-01",
                        }
                    ]
                )
            return _json_response(
                [
                    {
                        "mmsi": 999400101,
                        "msgtime": "2027-01-02T07:58:00Z",
                        "latitude": 0.5,
                        "longitude": 175.0,
                        "speedOverGround": 8.0,
                        "courseOverGround": 90.0,
                        "shipType": 70,
                        "name": "TEST-WEST-01",
                    },
                    {
                        "mmsi": 999400102,
                        "msgtime": "2027-01-02T07:57:00Z",
                        "latitude": 0.5,
                        "longitude": -175.0,
                        "speedOverGround": None,
                        "courseOverGround": None,
                        "shipType": 80,
                        "name": None,
                    },
                ]
            )
        raise AssertionError(f"Unexpected URL: {request.url}")

    adapter = BarentsWatchAdapter(
        client_id="synthetic-id",
        client_secret="synthetic-secret",
        transport=FakeTransport(_handler),
    )
    antimeridian = AreaQuery.from_bbox(-2.0, 170.0, 2.0, -170.0)

    first = adapter.fetch(antimeridian, now=NOW)
    assert first.records == ()
    assert first.metadata.http_status == 401
    assert token_calls == 1

    # 401 已清除快取，下次抓取必須重新取得 token 並拆分跨換日線 Polygon
    seen_polygons.clear()
    second = adapter.fetch(antimeridian, now=NOW + timedelta(seconds=10))
    assert token_calls == 2
    assert len(seen_polygons) == 2
    assert all(len(ring) == 5 and ring[0] == ring[-1] for ring in seen_polygons)
    assert seen_polygons[0][0] == [170.0, -2.0]
    assert seen_polygons[1][0] == [-180.0, -2.0]
    assert [r.mmsi for r in second.records] == ["999400101", "999400102"]


def test_extreme_retry_after_and_token_expires_in_clamped() -> None:
    extreme_retry = "999999999999999"
    assert (
        HttpResponse(429, {"Retry-After": extreme_retry}, b"").retry_after_sec(NOW)
        == MAX_RETRY_AFTER_SEC
    )

    ow_adapter = OpenWatersAdapter(
        transport=FakeTransport(
            lambda req: HttpResponse(429, {"Retry-After": extreme_retry}, b"")
        ),
        min_poll_interval_s=60.0,
    )
    area = AreaQuery(bbox=get_region("taiwan_strait").bbox)
    ow_batch = ow_adapter.fetch(area, now=NOW)
    assert ow_batch.metadata.http_status == 429
    assert ow_batch.metadata.retry_after_sec == MAX_RETRY_AFTER_SEC

    # 極端 expires_in 不得拋出 OverflowError，且應受 MAX_TOKEN_TTL_S 上限保護
    token_calls = 0

    def _extreme_ttl_handler(request: HttpRequest) -> HttpResponse:
        nonlocal token_calls
        if request.url == BARENTSWATCH_TOKEN_URL:
            token_calls += 1
            return _json_response({"access_token": "tok-huge", "expires_in": 1e20})
        return _json_response([])

    bw_adapter = BarentsWatchAdapter(
        client_id="synthetic-id",
        client_secret="synthetic-secret",
        transport=FakeTransport(_extreme_ttl_handler),
        token_refresh_margin_s=60.0,
    )
    norway = AreaQuery(bbox=get_region("norway_coast").bbox)
    bw_adapter.fetch(norway, now=NOW)
    assert token_calls == 1
    bw_adapter.fetch(norway, now=NOW + timedelta(seconds=MAX_TOKEN_TTL_S - 61))
    assert token_calls == 1
    bw_adapter.fetch(norway, now=NOW + timedelta(seconds=MAX_TOKEN_TTL_S - 60))
    assert token_calls == 2
