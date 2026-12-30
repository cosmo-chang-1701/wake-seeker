from dataclasses import replace
from pathlib import Path

import pytest

from api.pipeline.classifier import Prediction
from api.pipeline.config import DEFAULT_CONFIG_PATH, load_pipeline_config
from api.pipeline.events import (
    EventDraft,
    Link,
    RfObservation,
    TrackBreak,
    TrackFix,
    detect_ais_gaps,
    detect_dark_targets,
    detect_jumps,
)
from api.service_config import load_service_config
from simulator.settings import STATIONS

CONFIG = load_pipeline_config()
_GAP_MS = 31 * 60_000
_PREDICTION = Prediction(
    "unknown_target", {"known_vessel": 0.1, "unknown_target": 0.7, "noise": 0.2}
)


def _fix(raw_id: str, time_ms: int, lat: float = 10.5) -> TrackFix:
    return TrackFix(raw_id, "999000001", str(time_ms), time_ms, lat, 20.5, "cargo")


def _break(**overrides: object) -> TrackBreak:
    base = TrackBreak(
        "track:after",
        _fix("before", 0),
        _fix("after", _GAP_MS, lat=10.7),
        is_gap=True,
        is_jump=False,
        elapsed_ms=_GAP_MS,
        distance_m=22_000.0,
        implied_speed_kn=23.0,
    )
    return replace(base, **overrides)


def _rf(**overrides: object) -> RfObservation:
    # 時間位於中斷正中央，位置即內插點
    base = RfObservation(
        correlation_id="rf:r",
        raw_id="r",
        detection_id="RF-1",
        event_time="t",
        event_time_ms=_GAP_MS // 2,
        lat=10.6,
        lon=20.5,
        position_uncertainty_m=150.0,
        signal_strength_dbm=-70.0,
        fingerprint_id=None,
        status="unmatched",
        fingerprint_mmsi=None,
        gate_m=375.0,
        candidate_count=0,
        matched_mmsi=None,
    )
    return replace(base, **overrides)


def _fingerprinted(**overrides: object) -> RfObservation:
    """指紋歷史指向中斷船舶的偵測。"""
    return _rf(**({"fingerprint_id": "F", "fingerprint_mmsi": "999000001"} | overrides))


def _gap_drafts(*detections: RfObservation, gap: TrackBreak | None = None) -> list[EventDraft]:
    breaks = [gap or _break()]
    tracks = {"999000001": [breaks[0].before, breaks[0].after]}
    return detect_ais_gaps(breaks, detections, tracks, CONFIG.events, CONFIG.enrichment)


def _gaps(*detections: RfObservation, gap: TrackBreak | None = None) -> list[dict[str, object]]:
    return [draft.details for draft in _gap_drafts(*detections, gap=gap)]


def test_gap_spans_the_break_and_links_its_correlations() -> None:
    (draft,) = _gap_drafts(_rf())

    assert (draft.started_at_ms, draft.ended_at_ms) == (0, 1_860_000)
    assert (draft.lat, draft.lon) == (10.5, 20.5)
    assert draft.links == (Link("track:after", "subject"), Link("rf:r", "evidence"))


@pytest.mark.parametrize(
    ("detection", "basis"),
    [
        (_rf(), "nearby"),
        (_fingerprinted(), "fingerprint"),
        (_fingerprinted(status="matched", matched_mmsi="999000001"), "fingerprint"),
    ],
)
def test_gap_accepts_both_kinds_of_evidence(detection: RfObservation, basis: str) -> None:
    (details,) = _gaps(detection)

    assert details["evidence"] == [{"raw_id": "r", "detection_id": "RF-1", "basis": basis}]
    assert (details["duration_s"], details["threshold_s"]) == (1860.0, 1800)
    assert (details["track_before"], details["track_after"]) == (["before"], ["after"])


@pytest.mark.parametrize(
    "detection",
    [
        _rf(event_time_ms=0, lat=10.5),
        _rf(event_time_ms=_GAP_MS, lat=10.7),
        _rf(lat=10.7),
        _rf(status="matched", matched_mmsi="999000001"),
        _rf(status="matched", matched_mmsi="999000002"),
        _rf(fingerprint_id="F"),
        _rf(fingerprint_id="F", fingerprint_mmsi="999000002"),
        # 距中斷兩端約 100 公里，任何一端都到不了
        _fingerprinted(lat=11.5),
        # 只到得了中斷前或中斷後的其中一端
        _fingerprinted(lat=10.45),
        _fingerprinted(lat=10.75),
        # 指紋相符但已關聯到他船
        _fingerprinted(status="matched", matched_mmsi="999000002"),
    ],
)
def test_gap_needs_evidence(detection: RfObservation) -> None:
    assert _gaps(detection) == []
    assert _gaps() == []


def _round_trip(ship_type: str = "cargo") -> TrackBreak:
    """原地往返的中斷：推算位置即原點，推估航速為 0。"""
    after = replace(_fix("after", _GAP_MS), ship_type=ship_type)
    return _break(after=after, distance_m=0.0, implied_speed_kn=0.0)


def _implied_break(lat: float, speed_kn: float, duration_ms: int = _GAP_MS) -> TrackBreak:
    """兩端推估航速高於貨輪上限 25 節的中斷。"""
    return _break(
        after=_fix("after", duration_ms, lat=lat),
        elapsed_ms=duration_ms,
        distance_m=speed_kn * 1852 * duration_ms / 3_600_000,
        implied_speed_kn=speed_kn,
    )


def _accepted(detection: RfObservation, gap: TrackBreak | None = None) -> bool:
    drafts = _gaps(detection, gap=gap)
    if drafts:
        assert drafts[0]["evidence"][0]["basis"] == "fingerprint"
    return bool(drafts)


def test_gap_reach_allows_a_detour_beyond_the_straight_line() -> None:
    # 偵測距直線約 8.7 公里，超過 gap_nearby_m 但船速到得了
    detour = {"lat": 10.5, "lon": 20.58}

    assert _accepted(_fingerprinted(**detour), _round_trip())
    assert _gaps(_rf(**detour), gap=_round_trip()) == []


def test_gap_fingerprint_near_the_expected_position_needs_no_reach() -> None:
    # 距推算位置約 3.3 公里，但距中斷前定位約 14.5 公里，超出 25 節可達範圍
    assert _accepted(_fingerprinted(lat=10.63))
    # 兩端推估約 50 節時仍差一端到不了，距推算位置僅約 1.1 公里
    assert _accepted(_fingerprinted(lat=10.725), _implied_break(10.93, 50.0))


def test_gap_reach_uses_the_implied_speed_when_above_the_type_maximum() -> None:
    # 2 小時、約 50 節的中斷；偵測偏離推算位置約 7 公里，只有以推估航速才到得了
    two_hours = 120 * 60_000
    gap = _implied_break(12.166, 50.0, two_hours)
    detection = _fingerprinted(event_time_ms=two_hours // 2, lat=11.333, lon=20.564)

    assert _accepted(detection, gap)
    assert not _accepted(detection, replace(gap, implied_speed_kn=None))
    assert not _accepted(_fingerprinted(lat=10.80), _implied_break(10.93, 50.0))


def test_gap_reach_holds_when_ends_imply_more_than_the_jump_limit() -> None:
    # 兩端推估約 163 節，超過貨輪上限的 3 倍
    gap = _implied_break(11.9, 163.0)

    assert _accepted(_fingerprinted(lat=11.2, lon=20.56), gap)
    assert not _accepted(_fingerprinted(lat=11.5), gap)


def test_gap_reach_includes_the_detection_gate() -> None:
    # 距推算位置約 7 公里；距兩端約 13.1 公里，而 25 節只走得到約 12 公里
    position = {"lat": 10.6, "lon": 20.564}

    assert _accepted(_fingerprinted(**position, gate_m=2000.0))
    assert not _accepted(_fingerprinted(**position, gate_m=375.0))


def test_gap_reach_of_an_unknown_ship_type_uses_the_default_speed() -> None:
    # 距原點約 13.5 公里：預設 30 節到得了，貨輪 25 節到不了
    detection = _fingerprinted(lat=10.5, lon=20.6235)

    assert _accepted(detection, _round_trip("unknown"))
    assert not _accepted(detection, _round_trip("cargo"))


def _dark(detection: RfObservation, evidence: set[str] = frozenset()) -> int:
    drafts = detect_dark_targets(
        [detection], {"r": _PREDICTION}, ("m", "1"), evidence, CONFIG.events
    )
    return len(drafts)


def test_dark_target_rules() -> None:
    assert _dark(_rf()) == 1
    assert _dark(_rf(signal_strength_dbm=CONFIG.events.dark_signal_threshold_dbm)) == 0
    assert _dark(_rf(status="matched", matched_mmsi="999000001")) == 0
    assert _dark(_rf(status="matched", matched_mmsi="999000002")) == 0
    assert _dark(_rf(), {"rf:r"}) == 0


def test_jump_reports_the_applied_limit() -> None:
    (draft,) = detect_jumps([_break(is_gap=False, is_jump=True)], CONFIG.enrichment)

    assert (draft.anchor_raw_id, draft.confidence) == ("after", None)
    assert draft.details["speed_limit_kn"] == 75.0
    assert draft.details["previous_raw_id"] == "before"
    assert draft.details["same_time_tolerance_m"] is None


def test_same_instant_jump_records_the_distance_tolerance() -> None:
    jump = _break(is_gap=False, is_jump=True, elapsed_ms=0, implied_speed_kn=None)

    (draft,) = detect_jumps([jump], CONFIG.enrichment)

    assert draft.details["implied_speed_kn"] is None
    assert draft.details["same_time_tolerance_m"] == 500.0


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("gap_min_rf = 1\n", ""),
        ("gap_min_rf = 1\n", "gap_min_rf = 1\nextra = 1\n"),
        ("noise_floor_dbm = -95.0\n", ""),
        ("noise_floor_dbm = -95.0\n", "noise_floor_dbm = -95.0\nextra = 1\n"),
        ("heartbeat_silence_s = 300\n", ""),
        ("heartbeat_silence_s = 300\n", "heartbeat_silence_s = 300\nextra = 1\n"),
        ("station_min_heartbeats = 3\n", ""),
        ("station_min_heartbeats = 3\n", "station_min_heartbeats = 3\nextra = 1\n"),
        ("[events.station_positions]\n", "[unused]\n"),
    ],
)
def test_missing_or_extra_config_key_raises(tmp_path: Path, old: str, new: str) -> None:
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    assert old in text
    path = tmp_path / "pipeline.toml"
    path.write_text(text.replace(old, new), encoding="utf-8")

    with pytest.raises(TypeError):
        load_pipeline_config(path)


def test_station_settings_match_the_simulator_and_service_config() -> None:
    assert CONFIG.events.station_positions == {
        station_id: (lat, lon) for station_id, lat, lon in STATIONS
    }
    assert (
        CONFIG.enrichment.heartbeat_silence_s
        == load_service_config().stations.heartbeat_stale_after_s
    )


@pytest.mark.parametrize(
    "position",
    [
        "[24.95]",
        "[24.95, 121.92, 0.0]",
        "[90.5, 121.92]",
        "[24.95, -180.5]",
        "[nan, 121.92]",
        "[24.95, inf]",
    ],
)
def test_invalid_station_position_raises(tmp_path: Path, position: str) -> None:
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    old = "ST-01 = [24.95, 121.92]"
    assert old in text
    path = tmp_path / "pipeline.toml"
    path.write_text(text.replace(old, f"ST-01 = {position}"), encoding="utf-8")

    with pytest.raises(ValueError):
        load_pipeline_config(path)
