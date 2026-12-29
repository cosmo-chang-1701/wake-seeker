from dataclasses import replace

import pytest

from api.pipeline.config import load_pipeline_config
from api.pipeline.enrich import (
    AisEnrichment,
    AisFix,
    RfDetection,
    enrich_ais,
    enrich_rf,
    speed_limit_kn,
)

CONFIG = load_pipeline_config().enrichment
_MINUTE = 60_000


def _fix(number: int, time_ms: int, lat: float = 0.0, ship_type: str = "cargo") -> AisFix:
    return AisFix(f"r{number:02d}", "b", "999000001", time_ms, lat, 0.0, 10.0, 0.0, ship_type)


def _track(*points: tuple[int, float]) -> list[AisEnrichment]:
    """points 為（分鐘, 緯度）；緯度 0.1 度約 6 海里。"""
    fixes = [_fix(n, minute * _MINUTE, lat) for n, (minute, lat) in enumerate(points)]
    return enrich_ais(fixes, CONFIG)


def _flags(rows: list[AisEnrichment], name: str) -> list[int]:
    return [index for index, row in enumerate(rows) if getattr(row, name)]


def test_first_row_is_empty_and_leg_values_are_computed() -> None:
    first, second = _track((0, 0.0), (60, 0.1))

    assert (first.prev_raw_id, first.elapsed_ms, first.distance_m) == (None, None, None)
    assert first.implied_speed_kn is None
    assert (second.prev_raw_id, second.elapsed_ms) == ("r00", 3_600_000)
    assert second.distance_m == pytest.approx(11119.49, abs=0.01)
    assert second.implied_speed_kn == pytest.approx(11119.49 / 1852, abs=0.001)
    assert first.distance_to_shore_m > 0


@pytest.mark.parametrize(("extra_ms", "gap"), [(0, False), (1, True)])
def test_gap_threshold_is_exclusive(extra_ms: int, gap: bool) -> None:
    rows = enrich_ais([_fix(0, 0), _fix(1, 30 * _MINUTE + extra_ms)], CONFIG)

    assert (rows[1].is_gap, rows[1].segment_break) == (gap, gap)


def test_single_fix_jump_is_one_event_with_two_breaks() -> None:
    rows = _track((0, 0.0), (2, 0.1), (4, 0.0), (6, 0.0))

    assert _flags(rows, "is_jump") == [1]
    assert _flags(rows, "segment_break") == [1, 2]


def test_two_fix_excursion_is_one_event() -> None:
    rows = _track((0, 0.0), (2, 0.1), (4, 0.1001), (6, 0.0))

    assert _flags(rows, "is_jump") == [1]
    assert _flags(rows, "segment_break") == [1, 3]


def test_jump_after_return_window_is_a_new_event() -> None:
    # 永久位移後超過返回時窗，即使跳回原位也視為第二次跳變
    rows = _track((0, 0.0), (2, 0.1), (31, 0.1), (60, 0.1), (63, 0.1), (65, 0.0))

    assert _flags(rows, "is_jump") == [1, 5]


def test_speed_limit_depends_on_ship_type() -> None:
    # 2 分鐘 0.04 度約 72 節：超過 fishing 的 60 節，未超過未知船型的 90 節
    for ship_type, expected in (("fishing", True), ("unknown", False), ("passenger", False)):
        fixes = [_fix(0, 0), _fix(1, 2 * _MINUTE, 0.04, ship_type)]
        assert enrich_ais(fixes, CONFIG)[1].is_jump is expected


def test_speed_limit_is_factor_times_ship_type_maximum() -> None:
    assert speed_limit_kn("fishing", CONFIG) == 60.0
    assert speed_limit_kn("unknown", CONFIG) == 90.0


def test_same_time_fixes_far_apart_are_a_jump_without_speed() -> None:
    rows = _track((0, 0.0), (0, 0.5))

    assert (rows[1].elapsed_ms, rows[1].implied_speed_kn) == (0, None)
    assert (rows[1].is_jump, rows[1].segment_break) == (True, True)


# 緯度 0.004 度約 445 m、0.005 度約 556 m，分居容許值 500 m 兩側
@pytest.mark.parametrize(("lat", "jump"), [(0.004, False), (0.005, True)])
def test_same_time_tolerance(lat: float, jump: bool) -> None:
    rows = _track((0, 0.0), (0, lat))

    assert rows[1].implied_speed_kn is None
    assert (rows[1].is_jump, rows[1].segment_break) == (jump, jump)


def test_return_check_applies_same_time_rule() -> None:
    # 第三筆與跳變前位置同一時刻但相距約 11 公里，不是返回原軌跡，須另計一次跳變
    rows = _track((0, 0.0), (0, 0.5), (0, 0.1))

    assert _flags(rows, "is_jump") == [1, 2]


def test_return_to_anchor_at_same_time_is_not_a_second_jump() -> None:
    rows = _track((0, 0.0), (0, 0.5), (0, 0.001))

    assert _flags(rows, "is_jump") == [1]
    assert _flags(rows, "segment_break") == [1, 2]


@pytest.mark.parametrize("value", [-0.1, float("inf"), float("nan")])
def test_invalid_same_time_tolerance_raises(value: float) -> None:
    with pytest.raises(ValueError, match="same_time_tolerance_m"):
        replace(CONFIG, same_time_tolerance_m=value)


def test_zero_same_time_tolerance_is_accepted() -> None:
    config = replace(CONFIG, same_time_tolerance_m=0.0)

    rows = enrich_ais([_fix(0, 0), _fix(1, 0), _fix(2, 0, 0.0001)], config)

    assert _flags(rows, "is_jump") == [2]


def test_rf_delta_follows_same_fingerprint_only() -> None:
    def detection(number: int, signal: float, fingerprint: str | None) -> RfDetection:
        return RfDetection(f"r{number}", "b", number, 0.0, 0.0, signal, 100.0, fingerprint)

    rows = enrich_rf(
        [
            detection(3, -70.0, "A"),
            detection(1, -80.0, "A"),
            detection(2, -60.0, None),
            detection(4, -60.0, None),
        ],
        CONFIG,
    )

    assert [(r.raw_id, r.prev_raw_id, r.signal_delta_db) for r in rows] == [
        ("r1", None, None),
        ("r2", None, None),
        ("r3", "r1", 10.0),
        ("r4", None, None),
    ]
