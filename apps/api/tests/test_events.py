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
    )
    return replace(base, **overrides)


def _gap_drafts(*detections: RfObservation) -> list[EventDraft]:
    breaks = [_break()]
    tracks = {"999000001": [breaks[0].before, breaks[0].after]}
    return detect_ais_gaps(breaks, detections, tracks, CONFIG.events, CONFIG.enrichment)


def _gaps(*detections: RfObservation) -> list[dict[str, object]]:
    return [draft.details for draft in _gap_drafts(*detections)]


def test_gap_spans_the_break_and_links_its_correlations() -> None:
    (draft,) = _gap_drafts(_rf())

    assert (draft.started_at_ms, draft.ended_at_ms) == (0, 1_860_000)
    assert (draft.lat, draft.lon) == (10.5, 20.5)
    assert draft.links == (Link("track:after", "subject"), Link("rf:r", "evidence"))


@pytest.mark.parametrize(
    ("detection", "basis"),
    [
        (_rf(), "nearby"),
        (_rf(fingerprint_id="F", fingerprint_mmsi="999000001", lat=11.5), "fingerprint"),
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
        _rf(status="matched"),
        _rf(fingerprint_id="F"),
        _rf(fingerprint_id="F", fingerprint_mmsi="999000002"),
    ],
)
def test_gap_needs_evidence(detection: RfObservation) -> None:
    assert _gaps(detection) == []
    assert _gaps() == []


def _dark(detection: RfObservation, evidence: set[str] = frozenset()) -> int:
    drafts = detect_dark_targets(
        [detection], {"r": _PREDICTION}, ("m", "1"), evidence, CONFIG.events
    )
    return len(drafts)


def test_dark_target_rules() -> None:
    assert _dark(_rf()) == 1
    assert _dark(_rf(signal_strength_dbm=CONFIG.events.dark_signal_threshold_dbm)) == 0
    assert _dark(_rf(status="matched")) == 0
    assert _dark(_rf(), {"rf:r"}) == 0


def test_jump_reports_the_applied_limit() -> None:
    (draft,) = detect_jumps([_break(is_gap=False, is_jump=True)], CONFIG.enrichment)

    assert (draft.anchor_raw_id, draft.confidence) == ("after", None)
    assert draft.details["speed_limit_kn"] == 75.0
    assert draft.details["previous_raw_id"] == "before"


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
