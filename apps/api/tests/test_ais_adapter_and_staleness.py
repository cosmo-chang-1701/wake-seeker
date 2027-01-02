"""AIS 資料來源介面、SyntheticAdapter、時效評估與冷凍快照回歸測試（零外部網路）。"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from simulator import settings as sim_settings
from simulator.scenario import build_scenario

from api.ais_sources import (
    AisBatch,
    AisBatchMetadata,
    AisRecord,
    AreaQuery,
    BBox,
    SourceAdapter,
    StalenessThresholds,
    SyntheticAdapter,
    ensure_utc,
    evaluate_batch_staleness,
    evaluate_record_staleness,
    filter_situational_records,
)

FIXTURE_PATH = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "ais_sources"
    / "taiwan_strait_frozen_27h.json"
)


def _make_record(
    mmsi: str,
    position_at: datetime,
    *,
    received_at: datetime | None = None,
    lat: float = 24.7,
    lon: float = 122.2,
    sog: float = 10.0,
    cog: float = 90.0,
    source: str = "synthetic",
) -> AisRecord:
    return AisRecord(
        mmsi=mmsi,
        position_at=position_at,
        received_at=received_at or position_at,
        lat=lat,
        lon=lon,
        sog=sog,
        cog=cog,
        ship_type="cargo",
        name=None,
        source=source,
        station="ST-01",
    )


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


def test_ensure_utc_normalizes_and_rejects_naive() -> None:
    taipei = timezone(timedelta(hours=8))
    aware = datetime(2027, 1, 2, 11, 0, tzinfo=taipei)
    normalized = ensure_utc(aware)
    assert normalized.tzinfo == timezone.utc
    assert normalized == datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)

    with pytest.raises(ValueError, match="timezone-aware"):
        ensure_utc(datetime(2027, 1, 2, 3, 0))


def test_bbox_normal_antimeridian_and_validation() -> None:
    normal = BBox(min_lat=21.0, min_lon=118.0, max_lat=26.0, max_lon=123.0)
    assert normal.contains(24.0, 120.5)
    assert not normal.contains(27.0, 120.5)
    assert not normal.contains(24.0, 124.0)
    assert not normal.contains(math.nan, 120.5)

    antimeridian = BBox(min_lat=-10.0, min_lon=170.0, max_lat=10.0, max_lon=-170.0)
    assert antimeridian.contains(0.0, 175.0)
    assert antimeridian.contains(0.0, -175.0)
    assert antimeridian.contains(0.0, 180.0)
    assert antimeridian.contains(0.0, -180.0)
    assert not antimeridian.contains(0.0, 0.0)

    with pytest.raises(ValueError):
        BBox(min_lat=26.0, min_lon=118.0, max_lat=21.0, max_lon=123.0)
    with pytest.raises(ValueError):
        BBox(min_lat=-91.0, min_lon=0.0, max_lat=0.0, max_lon=10.0)
    with pytest.raises(ValueError):
        BBox(min_lat=0.0, min_lon=-181.0, max_lat=10.0, max_lon=10.0)
    with pytest.raises(ValueError):
        BBox(min_lat=0.0, min_lon=0.0, max_lat=math.inf, max_lon=10.0)


def test_area_query_bbox_and_center_radius() -> None:
    bbox_query = AreaQuery.from_bbox(21.0, 118.0, 26.0, 123.0)
    assert bbox_query.to_bbox() == BBox(21.0, 118.0, 26.0, 123.0)

    circle_query = AreaQuery.from_center_radius(24.7, 122.3, 30.0)
    circle_bbox = circle_query.to_bbox()
    assert circle_bbox.min_lat < 24.7 < circle_bbox.max_lat
    assert circle_bbox.min_lon < 122.3 < circle_bbox.max_lon

    polar_query = AreaQuery.from_center_radius(89.9, 10.0, 30.0)
    polar_bbox = polar_query.to_bbox()
    assert polar_bbox.max_lat == 90.0
    assert polar_bbox.min_lon == -180.0
    assert polar_bbox.max_lon == 180.0

    with pytest.raises(ValueError):
        AreaQuery()
    with pytest.raises(ValueError):
        AreaQuery(center_lat=24.0)
    with pytest.raises(ValueError):
        AreaQuery(center_lat=24.0, center_lon=120.0)
    with pytest.raises(ValueError):
        AreaQuery(
            bbox=BBox(21.0, 118.0, 26.0, 123.0),
            center_lat=24.0,
            center_lon=120.0,
            radius_nm=10.0,
        )
    with pytest.raises(ValueError):
        AreaQuery.from_center_radius(24.0, 120.0, 0.0)
    with pytest.raises(ValueError):
        AreaQuery.from_center_radius(24.0, 120.0, -5.0)
    with pytest.raises(ValueError):
        AreaQuery.from_center_radius(24.0, 120.0, math.nan)


def test_ais_record_and_metadata_validation() -> None:
    taipei = timezone(timedelta(hours=8))
    rec = _make_record(
        "999000001",
        datetime(2027, 1, 2, 11, 0, tzinfo=taipei),
        received_at=datetime(2027, 1, 2, 11, 1, tzinfo=taipei),
    )
    assert rec.position_at.tzinfo == timezone.utc
    assert rec.received_at.tzinfo == timezone.utc

    with pytest.raises(ValueError, match="timezone-aware"):
        _make_record("999000001", datetime(2027, 1, 2, 3, 0))
    with pytest.raises(ValueError):
        _make_record("999000001", datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc), lat=95.0)
    with pytest.raises(ValueError):
        _make_record("999000001", datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc), lon=-185.0)

    meta = AisBatchMetadata(
        truncated=False,
        http_status=200,
        retry_after_sec=60,
        attribution="fixture",
    )
    assert meta.retry_after_sec == 60

    with pytest.raises(ValueError):
        AisBatchMetadata(truncated=False, http_status=429, retry_after_sec=-1, attribution="x")
    with pytest.raises(ValueError):
        AisBatchMetadata(truncated=False, http_status=429, retry_after_sec=True, attribution="x")


def test_synthetic_adapter_protocol_determinism_and_attribution() -> None:
    adapter = SyntheticAdapter(seed=42, latest_only=True, anchor_to_now=False)
    assert isinstance(adapter, SourceAdapter)
    assert adapter.name == "synthetic"

    enclosing_area = AreaQuery.from_bbox(24.0, 121.5, 25.5, 123.0)
    first = adapter.fetch(enclosing_area)
    second = adapter.fetch(enclosing_area)

    assert first == second
    assert len(first.records) == sim_settings.VESSEL_COUNT
    assert first.metadata.truncated is False
    assert first.metadata.http_status is None
    assert first.metadata.retry_after_sec is None
    assert "synthetic" in first.metadata.attribution.lower()
    assert all(rec.source == "synthetic" for rec in first.records)
    assert all(
        sim_settings.VESSEL_LAT_RANGE[0] <= rec.lat <= sim_settings.VESSEL_LAT_RANGE[1]
        and sim_settings.VESSEL_LON_RANGE[0] <= rec.lon <= sim_settings.VESSEL_LON_RANGE[1]
        for rec in first.records
    )

    history_adapter = SyntheticAdapter(seed=42, latest_only=False)
    history_batch = history_adapter.fetch(enclosing_area)
    assert len(history_batch.records) > len(first.records)


@pytest.mark.parametrize(
    "area",
    [
        AreaQuery.from_bbox(21.0, 118.0, 26.0, 123.0),  # Taiwan Strait
        AreaQuery.from_bbox(59.0, 22.0, 60.6, 29.0),  # Gulf of Finland
        AreaQuery.from_bbox(-10.0, 170.0, 10.0, -170.0),  # Antimeridian
        AreaQuery.from_bbox(-10.0, 170.1, 10.0, -170.2),  # Antimeridian non-dyadic floats
    ],
)
def test_synthetic_adapter_remaps_into_arbitrary_area(area: AreaQuery) -> None:
    adapter = SyntheticAdapter(seed=42, latest_only=True)
    batch = adapter.fetch(area)
    target = area.to_bbox()
    assert len(batch.records) == sim_settings.VESSEL_COUNT
    assert all(target.contains(rec.lat, rec.lon) for rec in batch.records)


def test_synthetic_adapter_skips_missing_value_messages() -> None:
    scenario = build_scenario(42)
    raw_ais = [msg for msg in scenario.messages if msg.source == "ais"]
    invalid_count = sum(
        1
        for msg in raw_ais
        if any(msg.payload.get(key) is None for key in ("mmsi", "lat", "lon", "sog", "cog"))
    )
    assert invalid_count > 0

    adapter = SyntheticAdapter(seed=42, latest_only=False)
    batch = adapter.fetch(AreaQuery.from_bbox(24.0, 121.5, 25.5, 123.0))
    assert len(batch.records) == len(raw_ais) - invalid_count


def test_synthetic_adapter_anchor_to_now_is_fresh() -> None:
    now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    adapter = SyntheticAdapter(seed=42, latest_only=True, anchor_to_now=True)
    batch = adapter.fetch(AreaQuery.from_bbox(24.0, 121.5, 25.5, 123.0), now=now)

    report = evaluate_batch_staleness(batch, now=now)
    assert report.status == "fresh"
    assert report.live_count >= 1
    assert max(rec.position_at for rec in batch.records) == now


@pytest.mark.parametrize(
    ("age_s", "expected_level"),
    [
        (-10.0, "live"),
        (0.0, "live"),
        (900.0, "live"),
        (901.0, "stale"),
        (3600.0, "stale"),
        (3601.0, "expired"),
    ],
)
def test_record_staleness_boundaries(age_s: float, expected_level: str) -> None:
    now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    position_at = now - timedelta(seconds=age_s)
    result = evaluate_record_staleness(position_at, now=now)
    assert result.age_s == pytest.approx(age_s)
    assert result.level == expected_level


def test_custom_thresholds_and_validation() -> None:
    now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    thresholds = StalenessThresholds(
        live_max_age_s=60.0,
        stale_max_age_s=120.0,
        frozen_median_age_s=180.0,
    )
    assert evaluate_record_staleness(now - timedelta(seconds=61), now=now, thresholds=thresholds).level == "stale"
    assert evaluate_record_staleness(now - timedelta(seconds=121), now=now, thresholds=thresholds).level == "expired"

    with pytest.raises(ValueError):
        StalenessThresholds(live_max_age_s=120.0, stale_max_age_s=60.0)
    with pytest.raises(ValueError):
        StalenessThresholds(frozen_median_age_s=-1.0)
    with pytest.raises(ValueError):
        StalenessThresholds(live_max_age_s=True)  # type: ignore[arg-type]


def test_batch_staleness_empty_fresh_and_frozen_gate() -> None:
    now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    meta = AisBatchMetadata(truncated=False, http_status=200, retry_after_sec=None, attribution="test")

    empty_batch = AisBatch(records=(), metadata=meta)
    empty_report = evaluate_batch_staleness(empty_batch, now=now)
    assert empty_report.status == "empty"
    assert empty_report.median_age_s is None
    assert empty_report.fresh_ratio == 0.0
    assert empty_report.is_frozen_snapshot is False
    assert filter_situational_records(empty_batch, now=now) == ()

    mixed_fresh = AisBatch(
        records=(
            _make_record("999000001", now - timedelta(seconds=60)),
            _make_record("999000002", now - timedelta(seconds=1800)),
            _make_record("999000003", now - timedelta(seconds=5000)),
        ),
        metadata=meta,
    )
    fresh_report = evaluate_batch_staleness(mixed_fresh, now=now)
    assert fresh_report.status == "fresh"
    assert fresh_report.live_count == 1
    assert fresh_report.stale_count == 1
    assert fresh_report.expired_count == 1
    assert fresh_report.fresh_ratio == pytest.approx(1 / 3)
    kept = filter_situational_records(mixed_fresh, now=now)
    assert tuple(rec.mmsi for rec in kept) == ("999000001", "999000002")

    frozen_with_one_live = AisBatch(
        records=(
            _make_record("999000001", now - timedelta(seconds=60), received_at=now),
            _make_record("999000002", now - timedelta(hours=2), received_at=now),
            _make_record("999000003", now - timedelta(hours=3), received_at=now),
        ),
        metadata=meta,
    )
    frozen_report = evaluate_batch_staleness(frozen_with_one_live, now=now)
    assert frozen_report.live_count == 1
    assert frozen_report.is_frozen_snapshot is True
    assert frozen_report.status == "frozen_snapshot"
    assert filter_situational_records(frozen_with_one_live, now=now) == ()

    exact_boundary_batch = AisBatch(
        records=(
            _make_record("999000001", now - timedelta(seconds=3600)),
            _make_record("999000002", now - timedelta(seconds=3600)),
        ),
        metadata=meta,
    )
    boundary_report = evaluate_batch_staleness(exact_boundary_batch, now=now)
    assert boundary_report.median_age_s == pytest.approx(3600.0)
    assert boundary_report.is_frozen_snapshot is False
    assert boundary_report.status == "fresh"
    assert len(filter_situational_records(exact_boundary_batch, now=now)) == 2


def test_received_at_ignored_for_staleness() -> None:
    now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    meta = AisBatchMetadata(truncated=False, http_status=200, retry_after_sec=None, attribution="test")
    record = _make_record(
        "999000099",
        position_at=now - timedelta(hours=27),
        received_at=now,
    )
    batch = AisBatch(records=(record,), metadata=meta)
    report = evaluate_batch_staleness(batch, now=now)
    assert report.expired_count == 1
    assert report.live_count == 0
    assert report.is_frozen_snapshot is True
    assert report.status == "frozen_snapshot"
    assert filter_situational_records(batch, now=now) == ()


def test_taiwan_strait_frozen_27h_fixture_regression() -> None:
    batch, reference_now = _load_frozen_fixture()
    assert len(batch.records) == 10
    assert all(rec.mmsi.startswith("999") for rec in batch.records)
    assert all(rec.name is None for rec in batch.records)

    report = evaluate_batch_staleness(batch, now=reference_now)
    assert report.median_age_s is not None
    assert 26.5 * 3600 <= report.median_age_s <= 27.5 * 3600
    assert report.live_count == 0
    assert report.expired_count == len(batch.records)
    assert report.is_frozen_snapshot is True
    assert report.status == "frozen_snapshot"
    assert filter_situational_records(batch, now=reference_now) == ()
