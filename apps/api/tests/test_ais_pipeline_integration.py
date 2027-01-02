"""A 階段總驗收：AIS 來源層與五階段管線、品質報告、合併去重與唯讀 API 之離線整合測試。"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.ais_sources import (
    AVAILABLE_LIVE_EVENT_TYPES,
    BARENTSWATCH_CLIENT_ID_ENV,
    BARENTSWATCH_CLIENT_SECRET_ENV,
    DIGITRAFFIC_LOCATIONS_URL,
    DIGITRAFFIC_VESSELS_URL,
    NO_LIVE_SOURCE_NOTICE,
    UNAVAILABLE_LIVE_EVENT_TYPES,
    AisBatch,
    AisBatchMetadata,
    AisRecord,
    AisSourceRouter,
    AreaQuery,
    BarentsWatchAdapter,
    BBox,
    CoverageDeclaration,
    CoverageRegistry,
    DigitrafficAdapter,
    GlobalGrid,
    HttpRequest,
    HttpResponse,
    OpenWatersAdapter,
    RouterConfig,
    SyntheticAdapter,
    ais_batch_to_raw_batch,
    build_default_registry,
    build_runtime_router,
    load_runtime_settings,
    merge_batches,
)
from api.ais_sources.runtime import AisRuntimeContext, get_runtime_context
from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.reconcile import build_report
from api.pipeline.runner import run_pipeline

_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "ais_sources"
_REF_NOW = datetime(2027, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
_CONFIG = load_pipeline_config()


class _StubTransport:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        result: HttpResponse = self._handler(request)
        return result


def _load_fixture_bytes(name: str) -> bytes:
    return (_FIXTURES_DIR / name).read_bytes()


def _load_frozen_fixture() -> tuple[AisBatch, datetime]:
    data = json.loads((_FIXTURES_DIR / "taiwan_strait_frozen_27h.json").read_text("utf-8"))
    ref_now = datetime.fromisoformat(data["reference_now"])
    records = tuple(
        AisRecord(
            mmsi=item["mmsi"],
            position_at=datetime.fromisoformat(item["position_at"]),
            received_at=datetime.fromisoformat(item["received_at"]),
            lat=item["lat"],
            lon=item["lon"],
            sog=item["sog"],
            cog=item["cog"],
            ship_type=item["ship_type"],
            name=item["name"],
            source=item["source"],
            station=item["station"],
        )
        for item in data["records"]
    )
    meta = data["metadata"]
    batch = AisBatch(
        records=records,
        metadata=AisBatchMetadata(
            truncated=meta["truncated"],
            http_status=meta["http_status"],
            retry_after_sec=meta["retry_after_sec"],
            attribution=meta["attribution"],
        ),
    )
    return batch, ref_now


def _digitraffic_transport() -> _StubTransport:
    loc_bytes = _load_fixture_bytes("digitraffic_locations.json")
    vessel_bytes = _load_fixture_bytes("digitraffic_vessels.json")

    def handler(req: HttpRequest) -> HttpResponse:
        if req.url == DIGITRAFFIC_LOCATIONS_URL:
            return HttpResponse(200, {"Content-Type": "application/json"}, loc_bytes)
        if req.url == DIGITRAFFIC_VESSELS_URL:
            return HttpResponse(200, {"Content-Type": "application/json"}, vessel_bytes)
        return HttpResponse(404, {}, b"{}")

    return _StubTransport(handler)


def _record(
    mmsi: str,
    *,
    position_at: datetime,
    received_at: datetime,
    source: str,
    station: str | None = None,
    lat: float = 24.0,
    lon: float = 120.5,
    sog: float | None = 10.0,
    cog: float | None = 90.0,
    ship_type: str | None = "70",
    name: str | None = None,
) -> AisRecord:
    return AisRecord(
        mmsi=mmsi,
        position_at=position_at,
        received_at=received_at,
        lat=lat,
        lon=lon,
        sog=sog,
        cog=cog,
        ship_type=ship_type,
        name=name,
        source=source,
        station=station,
    )


def test_digitraffic_end_to_end_pipeline_and_graceful_quality_report(
    database: Database, tmp_path: Path
) -> None:
    adapter = DigitrafficAdapter(transport=_digitraffic_transport())
    area = AreaQuery.from_bbox(59.0, 22.0, 61.0, 30.0)
    # 參考時間設於 08:10Z，讓 999200001（07:58Z）為 live、999200002（07:50Z）為 stale
    now = datetime(2027, 1, 2, 8, 10, 0, tzinfo=timezone.utc)
    batch = adapter.fetch(area, now=now)

    bridged = ais_batch_to_raw_batch(batch, now=now, source_name="digitraffic_live.ndjson")
    assert bridged.frozen_snapshot is False
    assert bridged.total_input == 2
    assert bridged.live_count == 1
    assert bridged.stale_count == 1
    assert bridged.expired_count == 0
    assert bridged.skipped_invalid == 0
    assert len(bridged.raw_batch.messages) == 2

    run_pipeline(database, bridged.raw_batch, _CONFIG)

    raw_rows = database.fetch_all(
        "SELECT source, payload FROM raw_messages WHERE batch_id = ? ORDER BY seq",
        (bridged.raw_batch.batch_id,),
    )
    assert [row["source"] for row in raw_rows] == ["ais", "ais"]
    payloads = [json.loads(row["payload"]) for row in raw_rows]
    assert {p["ais_source"] for p in payloads} == {"digitraffic"}
    assert {p["staleness_level"] for p in payloads} == {"live", "stale"}
    for p in payloads:
        assert "station" in p
        assert "position_at" in p
        assert isinstance(p["age_s"], (int, float))
        assert p["vessel_name"] in {"TEST-VESSEL-01", "TEST-VESSEL-02"}

    truth_dir = tmp_path / "empty_truth"
    truth_dir.mkdir()
    report = build_report(database, bridged.raw_batch.batch_id, truth_dir)

    assert report["synthetic"] is False
    assert report["data_mode"] == "live"
    assert report["rf_available"] is False
    assert report["unavailable_event_types"] == list(UNAVAILABLE_LIVE_EVENT_TYPES)
    assert report["stale_count"] == 1
    assert report["expired_count"] == 0
    assert report["sources"]["ais"]["received"] == 2
    assert report["sources"]["ais"]["valid"] == 2
    assert report["sources"]["rf"]["received"] == 0
    assert report["sources"]["heartbeat"]["received"] == 0
    assert report["total"]["balanced"] is True
    assert report["reconciliation"]["status"] == "no_ground_truth"
    assert report["correlation"]["status"] == "available"


def test_live_ais_only_batch_still_evaluates_implausible_jump(
    database: Database, tmp_path: Path
) -> None:
    t0 = _REF_NOW - timedelta(minutes=3)
    t1 = _REF_NOW - timedelta(minutes=2)
    batch = AisBatch(
        records=(
            _record("999400001", position_at=t0, received_at=_REF_NOW, source="digitraffic", lat=60.0, lon=24.0),
            _record("999400001", position_at=t1, received_at=_REF_NOW, source="digitraffic", lat=62.0, lon=24.0),
        ),
        metadata=AisBatchMetadata(False, 200, None, "Fintraffic / digitraffic.fi, CC BY 4.0"),
    )
    bridged = ais_batch_to_raw_batch(batch, now=_REF_NOW, source_name="jump.ndjson")
    run_pipeline(database, bridged.raw_batch, _CONFIG)

    truth_dir = tmp_path / "empty_truth"
    truth_dir.mkdir()
    report = build_report(database, bridged.raw_batch.batch_id, truth_dir)
    assert report["data_mode"] == "live"
    assert report["rf_available"] is False
    assert report["correlation"]["status"] == "available"
    assert report["correlation"]["events"]["implausible_jump"] == 1
    assert report["correlation"]["events"]["dark_target"] == 0
    assert report["correlation"]["events"]["ais_gap"] == 0


def test_frozen_27h_fixture_is_completely_blocked_by_bridge() -> None:
    frozen_batch, ref_now = _load_frozen_fixture()
    result = ais_batch_to_raw_batch(
        frozen_batch, now=ref_now, source_name="frozen.ndjson"
    )
    assert result.frozen_snapshot is True
    assert result.total_input == 10
    assert result.live_count == 0
    assert result.stale_count == 0
    assert result.expired_count == 10
    assert result.raw_batch.messages == []
    assert result.attributions


def test_open_waters_missing_sog_cog_is_quarantined_honestly(
    database: Database,
) -> None:
    payload = _load_fixture_bytes("open_waters_geojson.json")
    transport = _StubTransport(
        lambda req: HttpResponse(200, {"Content-Type": "application/geo+json"}, payload)
    )
    adapter = OpenWatersAdapter(transport=transport)
    batch = adapter.fetch(AreaQuery.from_bbox(21.0, 118.0, 26.0, 123.0), now=_REF_NOW)

    bridged = ais_batch_to_raw_batch(batch, now=_REF_NOW, source_name="ow.ndjson")
    assert bridged.frozen_snapshot is False
    assert bridged.total_input == 3
    assert bridged.live_count == 2
    assert bridged.expired_count == 1
    # 僅保留未過期的兩筆（999300001 完整、999300002 缺 sog/cog）
    assert len(bridged.raw_batch.messages) == 2

    run_pipeline(database, bridged.raw_batch, _CONFIG)
    valid_rows = database.fetch_all(
        "SELECT mmsi, sog, cog FROM ais_positions WHERE batch_id = ?",
        (bridged.raw_batch.batch_id,),
    )
    assert len(valid_rows) == 1
    assert valid_rows[0]["mmsi"] == "999300001"

    quarantine_rows = database.fetch_all(
        "SELECT qr.reason, qr.field FROM quarantine q"
        " JOIN quarantine_reasons qr ON qr.raw_id = q.raw_id"
        " WHERE q.batch_id = ? ORDER BY qr.field",
        (bridged.raw_batch.batch_id,),
    )
    assert [(r["reason"], r["field"]) for r in quarantine_rows] == [
        ("missing_value", "cog"),
        ("missing_value", "sog"),
    ]


def test_merge_batches_dedupes_and_resolves_conflicts_deterministically() -> None:
    registry = build_default_registry()
    pos_t = _REF_NOW - timedelta(minutes=2)
    older_rx = _REF_NOW - timedelta(seconds=30)
    newer_rx = _REF_NOW

    # 999500001：received_at 較新者勝（即使 volunteer_live 勝過較舊的 official_live）
    # 999500002：received_at 相同，official_live 優先於 volunteer_live
    # 999500003：僅存在於 open_waters，保留原始 station provenance
    official = AisBatch(
        records=(
            _record("999500001", position_at=pos_t, received_at=older_rx, source="digitraffic", station=None, sog=10.0),
            _record("999500002", position_at=pos_t, received_at=newer_rx, source="digitraffic", station=None, sog=14.0),
        ),
        metadata=AisBatchMetadata(False, 200, None, "Fintraffic / digitraffic.fi, CC BY 4.0"),
    )
    volunteer = AisBatch(
        records=(
            _record("999500001", position_at=pos_t, received_at=newer_rx, source="open_waters", station="ST-OW-1", sog=11.5),
            _record("999500002", position_at=pos_t, received_at=newer_rx, source="open_waters", station="ST-OW-2", sog=12.0),
            _record("999500003", position_at=pos_t, received_at=newer_rx, source="open_waters", station="ST-OW-3", sog=8.0),
        ),
        metadata=AisBatchMetadata(True, 206, 45, "Open Waters AIS (https://openwaters.io/ais/)"),
    )

    merged = merge_batches(
        [("open_waters", volunteer), ("digitraffic", official)],
        registry,
    )
    by_mmsi = {r.mmsi: r for r in merged.records}
    assert set(by_mmsi) == {"999500001", "999500002", "999500003"}
    assert by_mmsi["999500001"].source == "open_waters"
    assert by_mmsi["999500001"].station == "ST-OW-1"
    assert by_mmsi["999500002"].source == "digitraffic"
    assert by_mmsi["999500002"].sog == 14.0
    assert by_mmsi["999500003"].source == "open_waters"
    assert by_mmsi["999500003"].station == "ST-OW-3"
    assert merged.metadata.truncated is True
    # http_status_severity 排序：(1, 206) > (1, 200)，保留較高嚴重度的部分回應狀態碼
    assert merged.metadata.http_status == 206
    assert merged.metadata.retry_after_sec == 45
    assert "digitraffic" in merged.metadata.attribution.lower()
    assert "open_waters" in merged.metadata.attribution.lower()
    assert "Fintraffic" in merged.metadata.attribution
    assert "Open Waters AIS" in merged.metadata.attribution


def test_open_waters_antimeridian_through_router_avoids_self_429() -> None:
    ow_payload = json.dumps(
        {
            "type": "FeatureCollection",
            "attribution": {"test": "Open Waters test fixture"},
            "truncated": False,
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [179.5, 10.0]},
                    "properties": {
                        "mmsi": 999600001,
                        "position_at": (_REF_NOW - timedelta(minutes=2)).isoformat(),
                        "sog": 10.0,
                        "cog": 90.0,
                        "type": 70,
                    },
                }
            ],
        }
    ).encode("utf-8")
    transport = _StubTransport(
        lambda req: HttpResponse(200, {"Content-Type": "application/geo+json"}, ow_payload)
    )
    adapter = OpenWatersAdapter(transport=transport)
    assert adapter.handles_antimeridian is True
    assert BarentsWatchAdapter.handles_antimeridian is True

    registry = CoverageRegistry()
    registry.register(
        CoverageDeclaration(
            source_name="open_waters",
            coverage_type="volunteer_live",
            global_coverage=True,
        )
    )
    router = AisSourceRouter(
        {"open_waters": adapter},
        registry,
        config=RouterConfig(use_synthetic=False),
    )

    antimeridian_area = AreaQuery.from_bbox(5.0, 175.0, 15.0, -175.0)
    result = router.fetch(antimeridian_area, now=_REF_NOW, region_key="pacific_date_line")

    assert result.active_source == "open_waters"
    assert result.is_synthetic is False
    assert result.metrics.healthy is True
    assert result.metrics.http_status == 200
    assert "rate_limited_429" not in result.failed_sources.get("open_waters", ())
    # 內部已自行拆分兩段，不應被路由器呼叫兩次而觸發 60 秒節流 429
    assert len(transport.requests) == 2
    assert len(result.batch.records) == 1


def test_barentswatch_from_env_accepts_explicit_mapping() -> None:
    adapter = BarentsWatchAdapter.from_env(
        env={
            BARENTSWATCH_CLIENT_ID_ENV: "test-id",
            BARENTSWATCH_CLIENT_SECRET_ENV: "test-secret",
        }
    )
    assert adapter.is_configured is True
    assert "test-secret" not in repr(adapter)


def test_runtime_settings_and_strict_mode_switch() -> None:
    default_settings = load_runtime_settings({})
    assert default_settings.mode == "synthetic"
    assert default_settings.region_id == "taiwan_strait"
    assert default_settings.merge_mode is False

    # AIS_MODE 環境變數已移除，即使傳入也不得影響載入結果（模式改由 DB 與前端按鈕控制）
    env_settings = load_runtime_settings(
        {"AIS_MODE": "live", "AIS_REGION": "gulf_of_finland", "AIS_MERGE_MODE": "true"}
    )
    assert env_settings.mode == "synthetic"
    assert env_settings.region_id == "gulf_of_finland"
    assert env_settings.merge_mode is True

    with pytest.raises(ValueError, match="AIS_REGION"):
        load_runtime_settings({"AIS_REGION": "unknown_ocean"})
    with pytest.raises(ValueError, match="AIS_MERGE_MODE"):
        load_runtime_settings({"AIS_MERGE_MODE": "maybe"})

    live_settings = replace(env_settings, mode="live")
    assert live_settings.mode == "live"

    # 合成模式絕不呼叫外部 HTTP 傳輸層
    synth_transport = _StubTransport(
        lambda req: (_ for _ in ()).throw(AssertionError("synthetic mode must not call HTTP"))
    )
    synth_router = build_runtime_router(default_settings, transport=synth_transport)
    synth_res = synth_router.fetch(
        AreaQuery.from_bbox(21.0, 118.0, 26.0, 123.0), now=_REF_NOW
    )
    assert synth_res.is_synthetic is True
    assert synth_res.active_source == "synthetic"
    assert synth_transport.requests == []

    # 真實模式全數不可用時回傳空批次與明確通知，絕不混入合成資料
    down_transport = _StubTransport(lambda req: HttpResponse(503, {}, b""))
    live_router = build_runtime_router(live_settings, env={}, transport=down_transport)
    live_res = live_router.fetch(
        AreaQuery.from_bbox(59.0, 22.0, 60.8, 30.2), now=_REF_NOW
    )
    assert live_res.is_synthetic is False
    assert live_res.active_source is None
    assert live_res.batch.records == ()
    assert live_res.unavailable_notice is not None
    assert live_res.unavailable_notice.startswith(NO_LIVE_SOURCE_NOTICE)


def test_ais_sources_read_only_api_endpoints(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)

    # 僅註冊區域性覆蓋來源（不註冊全球 open_waters），驗證無覆蓋網格明確標記 False
    regional_registry = CoverageRegistry()
    regional_registry.register(
        CoverageDeclaration(
            source_name="digitraffic",
            coverage_type="official_live",
            bboxes=(BBox(min_lat=58.0, min_lon=19.0, max_lat=66.5, max_lon=31.0),),
        )
    )
    router = AisSourceRouter(
        {"synthetic": SyntheticAdapter()},
        regional_registry,
        config=RouterConfig(use_synthetic=False),
    )
    router.fetch(
        AreaQuery.from_bbox(21.0, 118.0, 26.0, 123.0),
        now=_REF_NOW,
        region_key="taiwan_strait",
    )
    context = AisRuntimeContext(
        settings=replace(
            load_runtime_settings({"AIS_REGION": "gulf_of_finland"}), mode="live"
        ),
        registry=regional_registry,
        grid=GlobalGrid(10.0),
        router=router,
        configured_sources={
            "digitraffic": True,
            "open_waters": True,
            "barentswatch": False,
            "aishub": False,
            "global_fishing_watch": False,
            "satellite_ais": False,
        },
    )
    app.dependency_overrides[get_runtime_context] = lambda: context

    status_resp = client.get("/api/ais-sources/status")
    assert status_resp.status_code == 200
    status = status_resp.json()
    assert status["mode"] == "live"
    assert status["is_synthetic"] is False
    assert status["region_id"] == "gulf_of_finland"
    assert status["rf_available"] is False
    assert status["available_event_types"] == list(AVAILABLE_LIVE_EVENT_TYPES)
    assert status["unavailable_event_types"] == list(UNAVAILABLE_LIVE_EVENT_TYPES)
    assert status["unavailable_notice"]
    sources_by_name = {s["source_name"]: s for s in status["sources"]}
    assert sources_by_name["digitraffic"]["configured"] is True
    assert sources_by_name["barentswatch"]["configured"] is False
    assert sources_by_name["aishub"]["implemented"] is False

    coverage_resp = client.get("/api/ais-sources/coverage")
    assert coverage_resp.status_code == 200
    coverage = coverage_resp.json()
    assert coverage["step_deg"] == 10.0
    assert coverage["total_cells"] == 648
    assert coverage["covered_cells"] > 0
    assert coverage["uncovered_cells"] > 0
    assert coverage["covered_cells"] + coverage["uncovered_cells"] == 648
    uncovered = [c for c in coverage["cells"] if not c["has_coverage"]]
    assert all(c["best_source_type"] is None and c["candidate_sources"] == [] for c in uncovered)

    regions_resp = client.get("/api/ais-sources/regions")
    assert regions_resp.status_code == 200
    regions = regions_resp.json()
    assert regions["total"] == 15
    assert any(r["region_id"] == "taiwan_strait" for r in regions["items"])

    audit_resp = client.get("/api/ais-sources/audit")
    assert audit_resp.status_code == 200
    audit = audit_resp.json()
    assert audit["total"] == 1
    assert audit["items"][0]["region_key"] == "taiwan_strait"
    assert audit["items"][0]["new_source"] is None
    assert audit["items"][0]["reason"] == "no_live_source"
    assert audit["mode_audit"] == []


def test_ais_mode_toggle_persistence_rbac_and_append_only_audit(
    client: TestClient, database: Database
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    app.dependency_overrides[get_runtime_context] = lambda: AisRuntimeContext(
        settings=load_runtime_settings({}),
        registry=build_default_registry(),
        grid=GlobalGrid(10.0),
        router=AisSourceRouter(
            {"synthetic": SyntheticAdapter()},
            build_default_registry(),
            config=RouterConfig(use_synthetic=True),
        ),
        configured_sources={"digitraffic": True, "open_waters": True},
    )

    # 尚未寫入 DB 前預設為 synthetic，稽核為空
    initial = client.get("/api/ais-sources/status")
    assert initial.status_code == 200
    assert initial.json()["mode"] == "synthetic"
    assert initial.json()["is_synthetic"] is True

    # 缺漏、無效與 viewer 角色皆須拒絕（403）並寫入不可變 permission_denied 稽核紀錄
    for headers in ({}, {"X-Actor-Role": "superadmin"}, {"X-Actor-Role": "viewer"}):
        denied = client.post(
            "/api/ais-sources/mode",
            json={"mode": "live", "actor": "tester", "reason": "attempt"},
            headers=headers,
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "permission_denied"

    assert client.get("/api/ais-sources/status").json()["mode"] == "synthetic"

    # operator 可切換至 live，且狀態寫入 DB 後即使重查仍維持 live
    to_live = client.post(
        "/api/ais-sources/mode",
        json={"mode": "live", "actor": "op-1", "reason": "切到真實模式"},
        headers={"X-Actor-Role": "operator"},
    )
    assert to_live.status_code == 200
    body = to_live.json()
    assert body["mode"] == "live"
    assert body["is_synthetic"] is False
    assert body["previous_mode"] == "synthetic"
    assert body["rf_available"] is False
    assert body["unavailable_notice"]

    after_live = client.get("/api/ais-sources/status").json()
    assert after_live["mode"] == "live"
    assert after_live["is_synthetic"] is False
    assert after_live["rf_available"] is False

    # approver 可切回 synthetic
    to_synth = client.post(
        "/api/ais-sources/mode",
        json={"mode": "synthetic", "actor": "ap-1", "reason": "切回合成模式"},
        headers={"X-Actor-Role": "approver"},
    )
    assert to_synth.status_code == 200
    assert to_synth.json()["previous_mode"] == "live"
    assert to_synth.json()["mode"] == "synthetic"
    assert client.get("/api/ais-sources/status").json()["mode"] == "synthetic"

    # 驗證不可變模式切換稽核紀錄完整保存（3 筆拒絕 + 2 筆切換）
    audit = client.get("/api/ais-sources/audit").json()
    mode_audit = audit["mode_audit"]
    assert len(mode_audit) == 5
    actions = [entry["action"] for entry in mode_audit]
    assert actions.count("permission_denied") == 3
    assert actions.count("mode_changed") == 2

    # 驗證 append-only trigger 阻擋 UPDATE 與 DELETE
    with pytest.raises(Exception, match="ais_mode_audit_log"):
        with database.transaction():
            database.execute("UPDATE ais_mode_audit_log SET reason = 'tampered'")
    with pytest.raises(Exception, match="ais_mode_audit_log"):
        with database.transaction():
            database.execute("DELETE FROM ais_mode_audit_log")

    # 還原全域快取為預設 synthetic，避免影響後續測試
    from api.ais_sources.runtime import set_runtime_mode

    set_runtime_mode("synthetic")
