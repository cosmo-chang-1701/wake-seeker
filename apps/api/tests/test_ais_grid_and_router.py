"""全球網格、具名海域、覆蓋聲明與 AIS 來源路由器單元測試（零外部網路）。"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from api.ais_sources import (
    DEFAULT_GRID_STEP_DEG,
    NO_LIVE_SOURCE_NOTICE,
    AisBatch,
    AisBatchMetadata,
    AisRecord,
    AisSourceRouter,
    AreaQuery,
    BBox,
    CoverageDeclaration,
    CoverageRegistry,
    GlobalGrid,
    RouterConfig,
    SyntheticAdapter,
    dedupe_records,
    evaluate_source_health,
    get_region,
    list_regions,
    split_antimeridian_bbox,
)

FIXTURE_PATH = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "ais_sources"
    / "taiwan_strait_frozen_27h.json"
)

EXPECTED_REGION_IDS = {
    "taiwan_strait",
    "gulf_of_finland",
    "norway_coast",
    "strait_of_hormuz",
    "strait_of_malacca",
    "suez_canal",
    "panama_canal",
    "english_channel",
    "gibraltar",
    "bosphorus",
    "cape_of_good_hope",
    "us_east_coast",
    "us_west_coast",
    "japan_coast",
    "australia_coast",
}


def _make_record(
    mmsi: str,
    position_at: datetime,
    *,
    received_at: datetime | None = None,
    lat: float = 23.5,
    lon: float = 120.5,
    source: str = "official_a",
    station: str | None = "ST-01",
) -> AisRecord:
    return AisRecord(
        mmsi=mmsi,
        position_at=position_at,
        received_at=received_at or position_at,
        lat=lat,
        lon=lon,
        sog=10.0,
        cog=90.0,
        ship_type="cargo",
        name=None,
        source=source,
        station=station,
    )


def _make_batch(
    records: tuple[AisRecord, ...],
    *,
    http_status: int | None = 200,
    retry_after_sec: int | None = None,
    truncated: bool = False,
    attribution: str = "mock-source",
) -> AisBatch:
    return AisBatch(
        records=records,
        metadata=AisBatchMetadata(
            truncated=truncated,
            http_status=http_status,
            retry_after_sec=retry_after_sec,
            attribution=attribution,
        ),
    )


def _fresh_batch(
    source: str,
    now: datetime,
    *,
    count: int = 2,
    truncated: bool = False,
    lat: float = 23.5,
    lon: float = 120.5,
) -> AisBatch:
    records = tuple(
        _make_record(
            f"99900010{i}",
            now - timedelta(seconds=60 + i * 10),
            received_at=now,
            lat=lat,
            lon=lon,
            source=source,
        )
        for i in range(count)
    )
    return _make_batch(records, truncated=truncated, attribution=f"{source}-attr")


def _load_frozen_fixture() -> tuple[AisBatch, datetime]:
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    reference_now = datetime.fromisoformat(payload["reference_now"])
    meta_raw = payload["metadata"]
    metadata = AisBatchMetadata(
        truncated=meta_raw["truncated"],
        http_status=meta_raw["http_status"],
        retry_after_sec=meta_raw["retry_after_sec"],
        attribution=meta_raw["attribution"],
    )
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
        for item in payload["records"]
    )
    return AisBatch(records=records, metadata=metadata), reference_now


class _StubAdapter:
    """可記錄呼叫次數與查詢區段的可編程測試轉接器。"""

    def __init__(
        self,
        name: str,
        handler: Callable[[AreaQuery, datetime | None], AisBatch],
    ) -> None:
        self._name = name
        self._handler = handler
        self.calls: list[AreaQuery] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def fetch(self, area: AreaQuery, *, now: datetime | None = None) -> AisBatch:
        self.calls.append(area)
        return self._handler(area, now)


def _taiwan_registry() -> CoverageRegistry:
    tw = get_region("taiwan_strait").bbox
    registry = CoverageRegistry()
    registry.register(
        CoverageDeclaration(
            source_name="primary",
            coverage_type="official_live",
            bboxes=(tw,),
            attribution="primary-official",
        )
    )
    registry.register(
        CoverageDeclaration(
            source_name="secondary",
            coverage_type="volunteer_live",
            bboxes=(tw,),
            attribution="secondary-volunteer",
        )
    )
    return registry


def test_global_grid_defaults_edges_and_validation() -> None:
    grid = GlobalGrid()
    assert grid.step_deg == DEFAULT_GRID_STEP_DEG
    assert grid.lat_count == 18
    assert grid.lon_count == 36

    all_cells = grid.all_cells()
    assert len(all_cells) == 648
    assert len({cell.cell_id for cell in all_cells}) == 648

    sw = grid.cell_for_point(-90.0, -180.0)
    assert (sw.lat_idx, sw.lon_idx) == (0, 0)
    assert sw.cell_id == "g10_0_0"

    ne = grid.cell_for_point(90.0, 180.0)
    assert (ne.lat_idx, ne.lon_idx) == (17, 35)
    assert ne.max_lat == 90.0
    assert ne.max_lon == 180.0

    fine_grid = GlobalGrid(step_deg=5.0)
    assert fine_grid.lat_count == 36
    assert fine_grid.lon_count == 72

    for bad_step in (0.0, -10.0, 95.0, 7.0, 40.0, math.nan, math.inf, True):
        with pytest.raises(ValueError):
            GlobalGrid(step_deg=bad_step)

    with pytest.raises(ValueError):
        grid.cell_for_point(91.0, 0.0)
    with pytest.raises(ValueError):
        grid.cell_for_point(0.0, -181.0)
    with pytest.raises(ValueError):
        grid.cell_for_point(math.nan, 0.0)


def test_grid_cells_for_bbox_boundary_and_antimeridian() -> None:
    grid = GlobalGrid(10.0)

    exact = BBox(10.0, 20.0, 20.0, 30.0)
    exact_cells = grid.cells_for_bbox(exact)
    assert len(exact_cells) == 1
    assert (exact_cells[0].min_lat, exact_cells[0].max_lat) == (10.0, 20.0)
    assert (exact_cells[0].min_lon, exact_cells[0].max_lon) == (20.0, 30.0)

    point_bbox = BBox(20.0, 30.0, 20.0, 30.0)
    point_cells = grid.cells_for_bbox(point_bbox)
    assert len(point_cells) == 1
    assert (point_cells[0].min_lat, point_cells[0].min_lon) == (20.0, 30.0)

    normal_split = split_antimeridian_bbox(exact)
    assert normal_split == (exact,)

    crossing = BBox(-10.0, 170.0, 10.0, -170.0)
    segments = split_antimeridian_bbox(crossing)
    assert segments == (
        BBox(-10.0, 170.0, 10.0, 180.0),
        BBox(-10.0, -180.0, 10.0, -170.0),
    )

    cross_cells = grid.cells_for_bbox(crossing)
    assert [(c.lat_idx, c.lon_idx) for c in cross_cells] == [
        (8, 0),
        (8, 35),
        (9, 0),
        (9, 35),
    ]


def test_dedupe_records_newer_received_and_deterministic_tie_break() -> None:
    t0 = datetime(2027, 1, 2, 1, 0, tzinfo=timezone.utc)
    t1 = datetime(2027, 1, 2, 2, 0, tzinfo=timezone.utc)

    r_old = _make_record("999000002", t0, received_at=t0, source="a", station="S1")
    r_new = _make_record("999000002", t0, received_at=t1, source="b", station="S1")
    r_tie_low = _make_record("999000001", t0, received_at=t1, source="a", station=None)
    r_tie_high = _make_record("999000001", t0, received_at=t1, source="b", station="S2")

    deduped = dedupe_records([r_old, r_tie_low, r_new, r_tie_high])
    assert len(deduped) == 2
    assert deduped[0] == r_tie_high
    assert deduped[1] == r_new


def test_named_regions_catalog() -> None:
    regions = list_regions()
    assert len(regions) >= 15
    assert EXPECTED_REGION_IDS.issubset({r.region_id for r in regions})
    assert [r.region_id for r in regions] == sorted(r.region_id for r in regions)

    tw = get_region("taiwan_strait")
    assert tw.label == "台灣海峽"
    assert tw.bbox == BBox(21.0, 118.0, 26.0, 123.0)

    with pytest.raises(KeyError, match="Unknown named region"):
        get_region("nonexistent_sea")


def test_coverage_declaration_and_registry_priority() -> None:
    grid = GlobalGrid(10.0)
    registry = CoverageRegistry()

    with pytest.raises(ValueError):
        CoverageDeclaration(source_name="   ", coverage_type="official_live", global_coverage=True)
    with pytest.raises(ValueError):
        CoverageDeclaration(source_name="x", coverage_type="unknown", global_coverage=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        CoverageDeclaration(source_name="x", coverage_type="official_live")

    pacific_cross = BBox(-5.0, 175.0, 5.0, -175.0)
    registry.register(
        CoverageDeclaration(
            source_name="density_global",
            coverage_type="density",
            global_coverage=True,
        )
    )
    registry.register(
        CoverageDeclaration(
            source_name="vol_b",
            coverage_type="volunteer_live",
            bboxes=(BBox(20.0, 120.0, 30.0, 130.0),),
        )
    )
    registry.register(
        CoverageDeclaration(
            source_name="vol_a",
            coverage_type="volunteer_live",
            bboxes=(BBox(20.0, 120.0, 30.0, 130.0),),
        )
    )
    registry.register(
        CoverageDeclaration(
            source_name="off_pacific",
            coverage_type="official_live",
            bboxes=(pacific_cross,),
        )
    )

    with pytest.raises(ValueError, match="already registered"):
        registry.register(
            CoverageDeclaration(
                source_name="vol_a",
                coverage_type="volunteer_live",
                global_coverage=True,
            )
        )

    assert [d.source_name for d in registry.declarations()] == [
        "density_global",
        "off_pacific",
        "vol_a",
        "vol_b",
    ]
    assert registry.get("missing") is None

    # 邊界格線不應溢入鄰格 (10..20, 110..120)
    adj_cell = grid.cell_for_point(15.0, 115.0)
    assert registry.chain_for_cell(adj_cell) == ("density_global",)
    assert registry.chain_for_cell(adj_cell, fallback_source="synthetic") == (
        "density_global",
        "synthetic",
    )

    tw_cell = grid.cell_for_point(25.0, 125.0)
    assert registry.chain_for_cell(tw_cell) == ("vol_a", "vol_b", "density_global")

    area_chain = registry.resolve_area_chain(
        AreaQuery(bbox=pacific_cross),
        grid,
        fallback_source=None,
    )
    assert area_chain == ("off_pacific", "density_global")

    # 無全球來源覆蓋的公海網格回傳空鏈
    empty_registry = CoverageRegistry()
    open_ocean_cell = grid.cell_for_point(-45.0, -140.0)
    assert empty_registry.chain_for_cell(open_ocean_cell) == ()
    assert empty_registry.resolve_area_chain(AreaQuery.from_bbox(-45.0, -140.0, -41.0, -135.0), grid) == ()

    cell_map = empty_registry.chain_for_bbox(BBox(20.0, 120.0, 25.0, 125.0), grid)
    assert cell_map == {grid.cell_for_point(22.0, 122.0).cell_id: ()}


def test_router_config_validation_and_health_gates() -> None:
    now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)

    with pytest.raises(ValueError):
        RouterConfig(use_synthetic=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        RouterConfig(min_fresh_ratio=True)
    with pytest.raises(ValueError):
        RouterConfig(min_fresh_ratio=1.5)
    with pytest.raises(ValueError):
        RouterConfig(min_fresh_count=False)
    with pytest.raises(ValueError):
        RouterConfig(min_total_records=0)
    with pytest.raises(ValueError):
        RouterConfig(recovery_successes_required=0)
    with pytest.raises(ValueError):
        RouterConfig(default_rate_limit_backoff_s=0.0)

    config = RouterConfig()

    empty_metrics = evaluate_source_health(_make_batch(()), now=now, config=config)
    assert not empty_metrics.healthy
    assert "empty_response" in empty_metrics.failure_reasons
    assert "no_fresh_records" in empty_metrics.failure_reasons
    assert "low_fresh_ratio" in empty_metrics.failure_reasons

    fresh_metrics = evaluate_source_health(
        _fresh_batch("p", now), now=now, config=config
    )
    assert fresh_metrics.healthy

    rl_batch = _make_batch((), http_status=429, retry_after_sec=90)
    rl_metrics = evaluate_source_health(rl_batch, now=now, config=config)
    assert not rl_metrics.healthy
    assert "rate_limited_429" in rl_metrics.failure_reasons
    assert rl_metrics.retry_after_sec == 90

    err_batch = _make_batch(_fresh_batch("p", now).records, http_status=503)
    err_metrics = evaluate_source_health(err_batch, now=now, config=config)
    assert not err_metrics.healthy
    assert "http_error" in err_metrics.failure_reasons

    # 1 筆 live + 5 筆 stale：fresh_ratio = 1/6 < 0.20，不為 frozen 但未達比例門檻
    mixed_records = (_make_record("999000001", now - timedelta(seconds=60)),) + tuple(
        _make_record(f"99900001{i}", now - timedelta(seconds=1800)) for i in range(5)
    )
    low_ratio_metrics = evaluate_source_health(
        _make_batch(mixed_records, truncated=True), now=now, config=config
    )
    assert not low_ratio_metrics.healthy
    assert "low_fresh_ratio" in low_ratio_metrics.failure_reasons
    assert low_ratio_metrics.truncated is True


def test_router_synthetic_toggle_on_never_calls_real_adapters() -> None:
    now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    tw_area = AreaQuery(bbox=get_region("taiwan_strait").bbox)
    registry = _taiwan_registry()

    with pytest.raises(ValueError, match="use_synthetic=True"):
        AisSourceRouter(
            adapters={},
            registry=registry,
            config=RouterConfig(use_synthetic=True),
        )

    primary = _StubAdapter("primary", lambda a, n: _fresh_batch("primary", now))
    secondary = _StubAdapter("secondary", lambda a, n: _fresh_batch("secondary", now))
    synthetic = SyntheticAdapter(seed=42, anchor_to_now=True)

    router = AisSourceRouter(
        adapters={"primary": primary, "secondary": secondary, "synthetic": synthetic},
        registry=registry,
        config=RouterConfig(use_synthetic=True),
    )

    first = router.fetch(tw_area, now=now, region_key="taiwan_strait")
    second = router.fetch(tw_area, now=now + timedelta(minutes=1), region_key="taiwan_strait")

    assert first.is_synthetic is True
    assert first.active_source == "synthetic"
    assert first.unavailable_notice is None
    assert first.candidate_chain == ("synthetic",)
    assert first.failed_sources == {}
    assert all(rec.source == "synthetic" for rec in first.batch.records)
    assert primary.call_count == 0
    assert secondary.call_count == 0

    assert len(first.audit_events) == 1
    assert first.audit_events[0].reason == "synthetic_mode"
    assert second.audit_events == ()
    assert len(router.audit_log()) == 1


def test_router_real_mode_failover_frozen_fixture_and_no_synthetic_mixing() -> None:
    frozen_batch, reference_now = _load_frozen_fixture()
    tw_area = AreaQuery(bbox=get_region("taiwan_strait").bbox)

    registry = _taiwan_registry()
    # 即使誤將 synthetic 或異名 synthetic 類型來源註冊進覆蓋表，真實模式也必須完全排除
    registry.register(
        CoverageDeclaration(
            source_name="synthetic",
            coverage_type="synthetic",
            global_coverage=True,
        )
    )
    registry.register(
        CoverageDeclaration(
            source_name="alt_synthetic",
            coverage_type="synthetic",
            global_coverage=True,
        )
    )

    primary = _StubAdapter("primary", lambda a, n: frozen_batch)
    secondary = _StubAdapter(
        "secondary",
        lambda a, n: _fresh_batch("secondary", reference_now, truncated=True),
    )
    synthetic = _StubAdapter(
        "synthetic",
        lambda a, n: _fresh_batch("synthetic", reference_now),
    )
    alt_synthetic = _StubAdapter(
        "alt_synthetic",
        lambda a, n: _fresh_batch("alt_synthetic", reference_now),
    )

    router = AisSourceRouter(
        adapters={
            "primary": primary,
            "secondary": secondary,
            "synthetic": synthetic,
            "alt_synthetic": alt_synthetic,
        },
        registry=registry,
        config=RouterConfig(use_synthetic=False),
    )

    result = router.fetch(tw_area, now=reference_now, region_key="taiwan_strait")

    assert result.is_synthetic is False
    assert result.active_source == "secondary"
    assert result.unavailable_notice is None
    assert "synthetic" not in result.candidate_chain
    assert "alt_synthetic" not in result.candidate_chain
    assert "frozen_snapshot" in result.failed_sources["primary"]
    assert result.metrics.truncated is True
    assert synthetic.call_count == 0
    assert alt_synthetic.call_count == 0
    assert len(result.audit_events) == 1
    assert result.audit_events[0].new_source == "secondary"
    assert result.audit_events[0].reason == "initial_selection"


def test_router_real_mode_all_down_and_uncovered_return_empty_without_synthetic() -> None:
    now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    tw_area = AreaQuery(bbox=get_region("taiwan_strait").bbox)
    registry = _taiwan_registry()

    def _boom(area: AreaQuery, ts: datetime | None) -> AisBatch:
        raise RuntimeError("network timeout")

    primary = _StubAdapter("primary", _boom)
    secondary = _StubAdapter("secondary", lambda a, n: _make_batch((), http_status=502))
    synthetic = _StubAdapter("synthetic", lambda a, n: _fresh_batch("synthetic", now))

    router = AisSourceRouter(
        adapters={"primary": primary, "secondary": secondary, "synthetic": synthetic},
        registry=registry,
        config=RouterConfig(use_synthetic=False),
    )

    down_1 = router.fetch(tw_area, now=now, region_key="taiwan_strait")
    assert down_1.is_synthetic is False
    assert down_1.active_source is None
    assert down_1.batch.records == ()
    assert down_1.batch.metadata.http_status == 502
    assert down_1.unavailable_notice is not None
    assert down_1.unavailable_notice.startswith(NO_LIVE_SOURCE_NOTICE)
    assert "request_failed" in down_1.unavailable_notice
    assert "http_error" in down_1.unavailable_notice
    assert synthetic.call_count == 0
    assert len(down_1.audit_events) == 1
    assert down_1.audit_events[0].new_source is None

    # 連續不可用不重複灌水 None -> None 稽核事件
    down_2 = router.fetch(tw_area, now=now + timedelta(minutes=1), region_key="taiwan_strait")
    assert down_2.audit_events == ()

    # 未覆蓋公海區域：無 synthetic 轉接器註冊也能正常運作
    real_only_router = AisSourceRouter(
        adapters={"primary": primary},
        registry=registry,
        config=RouterConfig(use_synthetic=False),
    )
    uncovered = real_only_router.fetch(
        AreaQuery.from_bbox(-45.0, -140.0, -41.0, -135.0),
        now=now,
        region_key="open_ocean",
    )
    assert uncovered.active_source is None
    assert uncovered.is_synthetic is False
    assert uncovered.batch.records == ()
    assert uncovered.unavailable_notice is not None
    assert uncovered.unavailable_notice.startswith(NO_LIVE_SOURCE_NOTICE)
    assert "無覆蓋的真實來源" in uncovered.unavailable_notice


def test_router_hysteresis_recovery_and_streak_reset() -> None:
    t0 = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    tw_area = AreaQuery(bbox=get_region("taiwan_strait").bbox)
    registry = _taiwan_registry()

    primary_healthy = {"ok": False}
    secondary_healthy = {"ok": True}

    def _primary_handler(area: AreaQuery, ts: datetime | None) -> AisBatch:
        assert ts is not None
        if primary_healthy["ok"]:
            return _fresh_batch("primary", ts)
        return _make_batch((), http_status=503)

    def _secondary_handler(area: AreaQuery, ts: datetime | None) -> AisBatch:
        assert ts is not None
        if secondary_healthy["ok"]:
            return _fresh_batch("secondary", ts)
        return _make_batch((), http_status=503)

    router = AisSourceRouter(
        adapters={
            "primary": _StubAdapter("primary", _primary_handler),
            "secondary": _StubAdapter("secondary", _secondary_handler),
        },
        registry=registry,
        config=RouterConfig(use_synthetic=False, recovery_successes_required=3),
    )

    # 初始 primary 失敗，選用 secondary
    r0 = router.fetch(tw_area, now=t0, region_key="taiwan_strait")
    assert r0.active_source == "secondary"

    # primary 連續 2 次健康，未達 N=3 維持 secondary
    primary_healthy["ok"] = True
    r1 = router.fetch(tw_area, now=t0 + timedelta(minutes=1), region_key="taiwan_strait")
    r2 = router.fetch(tw_area, now=t0 + timedelta(minutes=2), region_key="taiwan_strait")
    assert r1.active_source == "secondary"
    assert r2.active_source == "secondary"
    assert "primary" not in r1.failed_sources
    assert r1.audit_events == ()
    assert r2.audit_events == ()

    # 第 3 次失敗，歸零
    primary_healthy["ok"] = False
    r3 = router.fetch(tw_area, now=t0 + timedelta(minutes=3), region_key="taiwan_strait")
    assert r3.active_source == "secondary"
    assert "http_error" in r3.failed_sources["primary"]

    # 重新連續 3 次健康才切換回 primary
    primary_healthy["ok"] = True
    r4 = router.fetch(tw_area, now=t0 + timedelta(minutes=4), region_key="taiwan_strait")
    r5 = router.fetch(tw_area, now=t0 + timedelta(minutes=5), region_key="taiwan_strait")
    assert r4.active_source == "secondary"
    assert r5.active_source == "secondary"

    r6 = router.fetch(tw_area, now=t0 + timedelta(minutes=6), region_key="taiwan_strait")
    assert r6.active_source == "primary"
    assert len(r6.audit_events) == 1
    assert r6.audit_events[0].previous_source == "secondary"
    assert r6.audit_events[0].new_source == "primary"
    assert r6.audit_events[0].reason == "recovered_after_hysteresis"
    assert r6.audit_events[0].consecutive_recovery_hits == 3

    # 邊界情境：觀察期間若 secondary 突發失敗，直接切換至健康的 primary 而非空回應
    primary_healthy["ok"] = False
    router.fetch(tw_area, now=t0 + timedelta(minutes=7), region_key="taiwan_strait")
    primary_healthy["ok"] = True
    secondary_healthy["ok"] = False
    r_edge = router.fetch(tw_area, now=t0 + timedelta(minutes=8), region_key="taiwan_strait")
    assert r_edge.active_source == "primary"
    assert r_edge.is_synthetic is False
    assert r_edge.audit_events[0].reason == "failover"

    audit_history = router.audit_log()
    assert [
        (ev.previous_source, ev.new_source, ev.reason, ev.consecutive_recovery_hits)
        for ev in audit_history
    ] == [
        (None, "secondary", "initial_selection", 0),
        ("secondary", "primary", "recovered_after_hysteresis", 3),
        ("primary", "secondary", "failover", 0),
        ("secondary", "primary", "failover", 1),
    ]


def test_router_rate_limit_429_retry_after_backoff() -> None:
    t0 = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    tw_area = AreaQuery(bbox=get_region("taiwan_strait").bbox)
    registry = _taiwan_registry()

    limited = True
    retry_after: int | None = 120

    def _primary_handler(area: AreaQuery, ts: datetime | None) -> AisBatch:
        assert ts is not None
        if limited:
            return _make_batch(
                (),
                http_status=429,
                retry_after_sec=retry_after,
            )
        return _fresh_batch("primary", ts)

    primary = _StubAdapter("primary", _primary_handler)
    secondary = _StubAdapter("secondary", lambda a, n: _fresh_batch("secondary", n or t0))

    router = AisSourceRouter(
        adapters={"primary": primary, "secondary": secondary},
        registry=registry,
        config=RouterConfig(
            use_synthetic=False,
            recovery_successes_required=1,
            default_rate_limit_backoff_s=60.0,
        ),
    )

    r1 = router.fetch(tw_area, now=t0, region_key="taiwan_strait")
    assert r1.active_source == "secondary"
    assert "rate_limited_429" in r1.failed_sources["primary"]
    assert primary.call_count == 1

    # 退避期間內不得再次呼叫 primary
    r2 = router.fetch(tw_area, now=t0 + timedelta(seconds=60), region_key="taiwan_strait")
    assert r2.active_source == "secondary"
    assert r2.failed_sources["primary"] == ("in_backoff",)
    assert primary.call_count == 1

    # 退避到期後恢復探測
    limited = False
    r3 = router.fetch(tw_area, now=t0 + timedelta(seconds=120), region_key="taiwan_strait")
    assert r3.active_source == "primary"
    assert primary.call_count == 2

    # 測試缺少 Retry-After 時改用 default_rate_limit_backoff_s
    limited = True
    retry_after = None
    r4 = router.fetch(tw_area, now=t0 + timedelta(seconds=200), region_key="taiwan_strait")
    assert r4.active_source == "secondary"
    assert primary.call_count == 3

    r5 = router.fetch(tw_area, now=t0 + timedelta(seconds=259), region_key="taiwan_strait")
    assert r5.failed_sources["primary"] == ("in_backoff",)
    assert primary.call_count == 3


def test_router_antimeridian_split_merges_dedupes_and_worst_status() -> None:
    now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    crossing_bbox = BBox(-5.0, 175.0, 5.0, -175.0)
    area = AreaQuery(bbox=crossing_bbox)

    registry = CoverageRegistry()
    registry.register(
        CoverageDeclaration(
            source_name="pacific_primary",
            coverage_type="official_live",
            bboxes=(crossing_bbox,),
        )
    )

    shared_rec_old = _make_record("999000500", now - timedelta(seconds=60), received_at=now - timedelta(seconds=30), lat=0.0, lon=180.0, source="pacific_primary")
    shared_rec_new = _make_record("999000500", now - timedelta(seconds=60), received_at=now, lat=0.0, lon=180.0, source="pacific_primary")
    west_only = _make_record("999000501", now - timedelta(seconds=30), lat=0.0, lon=176.0, source="pacific_primary")
    east_only = _make_record("999000502", now - timedelta(seconds=30), lat=0.0, lon=-176.0, source="pacific_primary")

    def _pacific_handler(seg_area: AreaQuery, ts: datetime | None) -> AisBatch:
        seg = seg_area.to_bbox()
        if seg.min_lon == 175.0:
            return _make_batch((west_only, shared_rec_old), http_status=200, truncated=False, attribution="seg-west")
        return _make_batch((east_only, shared_rec_new), http_status=200, truncated=True, attribution="seg-east")

    adapter = _StubAdapter("pacific_primary", _pacific_handler)
    router = AisSourceRouter(
        adapters={"pacific_primary": adapter},
        registry=registry,
        config=RouterConfig(use_synthetic=False),
    )

    res = router.fetch(area, now=now, region_key="pacific")
    assert adapter.call_count == 2
    assert [c.to_bbox() for c in adapter.calls] == list(split_antimeridian_bbox(crossing_bbox))
    assert len(res.batch.records) == 3
    assert shared_rec_new in res.batch.records
    assert shared_rec_old not in res.batch.records
    assert res.batch.metadata.truncated is True
    assert res.metrics.truncated is True
    assert res.batch.metadata.attribution == "seg-west; seg-east"

    # 其中一段 429、另一段 500：最嚴重狀態應選 429 並取最大 retry_after_sec
    def _mixed_error(seg_area: AreaQuery, ts: datetime | None) -> AisBatch:
        seg = seg_area.to_bbox()
        if seg.min_lon == 175.0:
            return _make_batch((), http_status=500, retry_after_sec=10)
        return _make_batch((), http_status=429, retry_after_sec=45)

    err_router = AisSourceRouter(
        adapters={"pacific_primary": _StubAdapter("pacific_primary", _mixed_error)},
        registry=registry,
        config=RouterConfig(use_synthetic=False),
    )
    err_res = err_router.fetch(area, now=now, region_key="pacific")
    assert err_res.active_source is None
    assert err_res.batch.metadata.http_status == 429
    assert err_res.batch.metadata.retry_after_sec == 45
