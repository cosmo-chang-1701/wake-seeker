import ast
import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import api.pipeline
from api.db import Database
from api.dispositions import record_disposition
from api.event_queries import get_event_detail
from api.pipeline import serve
from api.pipeline.classifier import Prediction, RuleBaselineClassifier
from api.pipeline.config import load_pipeline_config
from api.pipeline.features import FEATURE_VERSION
from api.pipeline.messages import RawBatch, RawMessage
from api.pipeline.quality import measure_batch
from api.pipeline.queries import StagePrerequisiteError
from api.pipeline.runner import rerun_batch, run_landing, run_pipeline, run_single_stage
from api.pipeline.serve import serve_batch
from api.schemas.events import DispositionRequest
from api.tests.factories import (
    FixedClassifier,
    ais,
    copy_features,
    heartbeat,
    make_batch,
    message,
    rerun_counts,
    rf,
    table_counts,
)

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T09:00:05.000Z"


def _ais(timestamp: str, **overrides: Any) -> RawMessage:
    return message("ais", ais(timestamp=timestamp, **overrides), _RECEIVED)


def _rf(event_id: str, timestamp: str, **overrides: Any) -> RawMessage:
    values = {"event_id": event_id, "timestamp": timestamp, "signal_strength_dbm": -70.0}
    return message("rf", rf(**(values | overrides)), _RECEIVED)


def _gap_ais() -> list[RawMessage]:
    return [_ais("2026-01-01T00:00:00Z"), _ais("2026-01-01T00:31:00Z")]


def _messages() -> list[RawMessage]:
    """一次中斷（附 RF 佐證）、一個暗目標、一次跳變後返回。"""
    other = {"mmsi": "999000002", "sog": 0.0}
    return [
        *_gap_ais(),
        _rf("RF-GAP", "2026-01-01T00:15:00Z"),
        _rf("RF-DARK", "2026-01-01T05:00:00Z"),
        _ais("2026-01-01T02:00:00Z", lat=12.0, **other),
        _ais("2026-01-01T02:01:00Z", lat=13.0, **other),
        _ais("2026-01-01T02:02:00Z", lat=12.0, **other),
    ]


def _load(
    database: Database, tmp_path: Path, messages: list[RawMessage], name: str = "a.jsonl"
) -> RawBatch:
    batch = make_batch(tmp_path, messages, name)
    run_pipeline(database, batch, CONFIG)
    return batch


def _events(database: Database) -> list[dict[str, Any]]:
    return database.fetch_all("SELECT * FROM events ORDER BY event_type, anchor_raw_id")


def _types(database: Database) -> list[str]:
    return [row["event_type"] for row in _events(database) if row["is_current"]]


def test_produces_one_event_of_each_type(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path, _messages())

    events = _events(database)

    assert [e["event_type"] for e in events] == ["ais_gap", "dark_target", "implausible_jump"]
    assert {e["status"] for e in events} == {"pending"}
    gap, dark, jump = events
    assert (gap["mmsi"], gap["confidence"], gap["anchor_raw_id"]) == (
        "999000001",
        None,
        f"{batch.batch_id}:000002",
    )
    assert (dark["mmsi"], dark["anchor_raw_id"]) == (None, f"{batch.batch_id}:000004")
    assert dark["confidence"] == json.loads(dark["details_json"])["probabilities"]["unknown_target"]
    assert jump["anchor_raw_id"] == f"{batch.batch_id}:000006"
    vessels = database.fetch_all("SELECT mmsi, last_raw_id FROM vessels ORDER BY mmsi")
    assert [v["last_raw_id"] for v in vessels] == [
        f"{batch.batch_id}:000002",
        f"{batch.batch_id}:000007",
    ]
    report = measure_batch(database, batch.batch_id).to_report()["correlation"]
    assert report["status"] == "available"
    assert (report["evaluated"], report["matched"], report["unmatched"]) == (2, 0, 2)
    assert report["success_rate"] == 0.0
    assert report["events"] == {
        "ais_gap": 1,
        "dark_target": 1,
        "implausible_jump": 1,
        "station_degraded": 0,
    }


def test_every_event_traces_back_to_raw_payloads(database: Database, tmp_path: Path) -> None:
    _load(database, tmp_path, _messages())

    rows = database.fetch_all(
        "SELECT e.event_type, l.role, c.matched_raw_id, a.payload AS anchor_payload,"
        " m.payload AS matched_payload"
        " FROM events e JOIN event_correlations l ON l.event_id = e.event_id"
        " JOIN correlations c ON c.correlation_id = l.correlation_id"
        " JOIN normalized_messages n ON n.raw_id = c.anchor_raw_id"
        " JOIN raw_messages a ON a.raw_id = n.raw_id"
        " LEFT JOIN normalized_messages p ON p.raw_id = c.matched_raw_id"
        " LEFT JOIN raw_messages m ON m.raw_id = p.raw_id"
        " WHERE e.is_current = 1"
    )

    assert {r["event_type"] for r in rows if r["role"] == "subject"} == set(_types(database))
    assert len([r for r in rows if r["role"] == "subject"]) == len(_types(database))
    for row in rows:
        assert row["anchor_payload"]
        assert (row["matched_payload"] is None) == (row["matched_raw_id"] is None)
    (evidence,) = [r for r in rows if r["role"] == "evidence"]
    assert evidence["event_type"] == "ais_gap"
    assert json.loads(evidence["anchor_payload"])["event_id"] == "RF-GAP"
    assert {r["event_type"] for r in rows if r["matched_payload"]} == {
        "ais_gap",
        "implausible_jump",
    }


def test_rerun_keeps_disposition_and_adds_nothing(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path, _messages())
    database.execute("UPDATE events SET status = 'confirmed' WHERE event_type = 'dark_target'")
    events, counts = _events(database), rerun_counts(database)

    run_pipeline(database, batch, CONFIG)

    assert _events(database) == events
    assert rerun_counts(database) == counts


def test_obsolete_event_is_kept_but_not_current(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path, _messages())
    database.execute("UPDATE events SET status = 'monitoring' WHERE event_type = 'dark_target'")
    links = table_counts(database)["event_correlations"]
    strict = replace(CONFIG, events=replace(CONFIG.events, dark_signal_threshold_dbm=-60.0))

    counts = serve_batch(database, batch.batch_id, strict)

    assert (counts.output_count, counts.new_count) == (2, 0)
    (dark,) = [e for e in _events(database) if e["event_type"] == "dark_target"]
    assert (dark["is_current"], dark["status"]) == (0, "monitoring")
    assert table_counts(database)["event_correlations"] == links


def test_failure_midway_rolls_back(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = make_batch(tmp_path, _messages())
    run_landing(database, batch)
    for stage in ("normalize", "dedupe_validate", "enrich_correlate"):
        run_single_stage(database, stage, batch.batch_id, CONFIG)

    def explode(*args: object) -> None:
        raise RuntimeError("中途失敗")

    # 此時船舶與推論紀錄已寫入
    monkeypatch.setattr(serve, "_upsert_events", explode)
    with pytest.raises(RuntimeError, match="中途失敗"):
        run_single_stage(database, "serve", batch.batch_id, CONFIG)

    counts = table_counts(database)
    assert (counts["vessels"], counts["inference_records"], counts["events"]) == (0, 0, 0)


def test_failed_rerun_leaves_events_current(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = _load(database, tmp_path, _messages())
    events = _events(database)

    def explode(*args: object) -> None:
        raise RuntimeError("中途失敗")

    # 此時既有事件已暫時標記為失效
    monkeypatch.setattr(serve, "_upsert_events", explode)
    with pytest.raises(RuntimeError, match="中途失敗"):
        run_single_stage(database, "serve", batch.batch_id, CONFIG)

    assert _events(database) == events
    assert [e["is_current"] for e in events] == [1, 1, 1]


def _inferences(database: Database) -> list[dict[str, Any]]:
    return database.fetch_all(
        "SELECT * FROM inference_records ORDER BY model_name, raw_id, inference_seq"
    )


def _sequences(records: list[dict[str, Any]]) -> list[tuple[str, int]]:
    return [(r["raw_id"], r["inference_seq"]) for r in records]


def _expected_sequences(batch: RawBatch, runs: int) -> list[tuple[str, int]]:
    """_messages 的兩筆 RF 偵測各推論 runs 次。"""
    return [
        (f"{batch.batch_id}:{line:06d}", seq) for line in (3, 4) for seq in range(1, runs + 1)
    ]


def test_every_serve_run_adds_one_record_per_detection(
    database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path, _messages())
    first = _inferences(database)

    serve_batch(database, batch.batch_id, CONFIG)
    second = _inferences(database)
    serve_batch(database, batch.batch_id, CONFIG)
    third = _inferences(database)

    assert _sequences(third) == _expected_sequences(batch, 3)
    assert len({r["inference_id"] for r in third}) == 6
    # 既有紀錄逐欄不變
    assert [r for r in third if r["inference_seq"] <= 1] == first
    assert [r for r in third if r["inference_seq"] <= 2] == second

    # 序號依模型各自編排
    serve_batch(database, batch.batch_id, CONFIG, _StubClassifier())

    stub = [r for r in _inferences(database) if r["model_name"] == "stub"]
    assert _sequences(stub) == _expected_sequences(batch, 1)


@pytest.mark.parametrize(
    ("version", "feature_version"),
    [("next-model", FEATURE_VERSION), (None, "next-features")],
    ids=["model-version", "feature-version"],
)
def test_a_new_version_starts_its_own_sequence(
    database: Database, tmp_path: Path, version: str | None, feature_version: str
) -> None:
    batch = _load(database, tmp_path, _messages())
    serve_batch(database, batch.batch_id, CONFIG)
    active = RuleBaselineClassifier(CONFIG.classifier)
    if feature_version != active.feature_version:
        copy_features(database, active.feature_version, feature_version)
    other = FixedClassifier(active.name, version or active.version, feature_version, "noise")

    serve_batch(database, batch.batch_id, CONFIG, other)

    added = [
        r
        for r in _inferences(database)
        if (r["model_version"], r["feature_version"]) == (other.version, feature_version)
    ]
    assert _sequences(added) == _expected_sequences(batch, 1)


def test_reimport_adds_inferences_and_nothing_else(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path, _messages())
    first = _inferences(database)
    counts = rerun_counts(database)

    run_pipeline(database, batch, CONFIG)
    run_pipeline(database, batch, CONFIG)

    records = _inferences(database)
    assert _sequences(records) == _expected_sequences(batch, 3)
    assert len({r["inference_id"] for r in records}) == 6
    assert [r for r in records if r["inference_seq"] == 1] == first
    assert rerun_counts(database) == counts


def test_failed_rerun_leaves_inference_records_unchanged(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = _load(database, tmp_path, _messages())
    serve_batch(database, batch.batch_id, CONFIG)
    records = _inferences(database)
    assert _sequences(records) == _expected_sequences(batch, 2)

    def explode(*args: object) -> None:
        raise RuntimeError("中途失敗")

    # 此時本次的推論紀錄已寫入
    with monkeypatch.context() as patched:
        patched.setattr(serve, "_upsert_events", explode)
        with pytest.raises(RuntimeError, match="中途失敗"):
            run_single_stage(database, "serve", batch.batch_id, CONFIG)

    assert _inferences(database) == records

    run_single_stage(database, "serve", batch.batch_id, CONFIG)

    assert _sequences(_inferences(database)) == _expected_sequences(batch, 3)


def test_track_break_with_a_removed_fix_raises(database: Database, tmp_path: Path) -> None:
    first_fix = _ais("2026-01-01T00:00:00Z")
    first = _load(database, tmp_path, [first_fix])
    second = _load(
        database,
        tmp_path,
        [
            first_fix,
            _ais("2026-01-01T00:31:00Z", sog=5.0),
            _rf("RF-GAP", "2026-01-01T00:15:00Z"),
        ],
        "b.jsonl",
    )
    events = _events(database)
    assert _types(database) == ["ais_gap"]

    # 僅前一筆定位（12 節）超過較嚴格的上限而被第一批隔離
    run_single_stage(database, "dedupe_validate", first.batch_id, replace(CONFIG, sog_max=10.0))
    with pytest.raises(RuntimeError, match="重跑 enrich_correlate"):
        serve_batch(database, second.batch_id, CONFIG)
    assert _events(database) == events

    run_single_stage(database, "enrich_correlate", second.batch_id, CONFIG)
    serve_batch(database, second.batch_id, CONFIG)
    assert _types(database) == ["dark_target"]


def _vessels(database: Database) -> dict[str, dict[str, Any]]:
    rows = database.fetch_all("SELECT * FROM vessels")
    return {row["mmsi"]: row for row in rows}


def test_vessel_with_every_fix_quarantined_is_removed(
    database: Database, tmp_path: Path
) -> None:
    batch = _load(
        database,
        tmp_path,
        [
            _ais("2026-01-01T00:00:00Z"),
            _ais("2026-01-01T00:10:00Z"),
            _ais("2026-01-01T00:00:00Z", mmsi="999000002", sog=5.0),
        ],
    )
    before = _vessels(database)
    assert set(before) == {"999000001", "999000002"}
    strict = replace(CONFIG, sog_max=10.0)

    rerun_batch(database, batch.batch_id, strict)

    assert _vessels(database) == {"999000002": before["999000002"]}
    vessels, counts = _vessels(database), rerun_counts(database)

    rerun_batch(database, batch.batch_id, strict)

    assert (_vessels(database), rerun_counts(database)) == (vessels, counts)


def test_vessel_falls_back_to_the_newest_fix_left_in_another_batch(
    database: Database, tmp_path: Path
) -> None:
    first = _load(
        database,
        tmp_path,
        [
            _ais("2026-01-01T00:00:00Z", sog=5.0),
            _ais("2026-01-01T00:10:00Z", sog=5.0),
            _ais("2026-01-01T00:00:00Z", mmsi="999000002", sog=5.0),
        ],
    )
    # 本批次只有一筆定位，隔離後其內容不再包含這艘船
    second = _load(database, tmp_path, [_ais("2026-01-01T00:20:00Z")], "b.jsonl")
    before = _vessels(database)
    assert before["999000001"]["last_raw_id"] == f"{second.batch_id}:000001"
    strict = replace(CONFIG, sog_max=10.0)

    rerun_batch(database, second.batch_id, strict)

    after = _vessels(database)
    vessel = after["999000001"]
    assert (vessel["last_raw_id"], vessel["batch_id"], vessel["last_event_time"]) == (
        f"{first.batch_id}:000002",
        first.batch_id,
        "2026-01-01T00:10:00.000Z",
    )
    assert vessel["sog"] == 5.0
    assert after["999000002"] == before["999000002"]
    counts = rerun_counts(database)

    rerun_batch(database, second.batch_id, strict)

    assert (_vessels(database), rerun_counts(database)) == (after, counts)


def test_serving_another_batch_repairs_vessels_left_stale(
    database: Database, tmp_path: Path
) -> None:
    first = _load(
        database,
        tmp_path,
        [
            _ais("2026-01-01T00:00:00Z", sog=5.0),
            _ais("2026-01-01T00:10:00Z"),
            _ais("2026-01-01T00:00:00Z", mmsi="999000003"),
        ],
    )
    second = _load(
        database,
        tmp_path,
        [_ais("2026-01-01T00:00:00Z", mmsi="999000002", sog=5.0)],
        "b.jsonl",
    )
    before = _vessels(database)
    assert set(before) == {"999000001", "999000002", "999000003"}
    strict = replace(CONFIG, sog_max=10.0)

    run_single_stage(database, "dedupe_validate", first.batch_id, strict)
    serve_batch(database, second.batch_id, strict)

    after = _vessels(database)
    assert set(after) == {"999000001", "999000002"}
    assert after["999000001"]["last_raw_id"] == f"{first.batch_id}:000001"
    assert after["999000002"] == before["999000002"]


def test_cross_batch_gap_evidence_retires_dark_target_on_rerun(
    database: Database, tmp_path: Path
) -> None:
    """記錄規格行為：兩事件並存至持有 dark_target 的批次重跑 serve 為止。"""
    shared = [_ais("2026-01-01T00:00:00Z"), _rf("RF-1", "2026-01-01T00:15:00Z")]
    first = _load(database, tmp_path, shared)
    assert _types(database) == ["dark_target"]
    database.execute("UPDATE events SET status = 'confirmed'")

    second = _load(database, tmp_path, [*shared, _ais("2026-01-01T00:31:00Z")], "b.jsonl")

    gap, dark = _events(database)
    assert (gap["event_type"], gap["batch_id"], gap["is_current"]) == ("ais_gap", second.batch_id, 1)
    assert (dark["batch_id"], dark["is_current"]) == (first.batch_id, 1)

    run_single_stage(database, "serve", first.batch_id, CONFIG)

    gap, dark = _events(database)
    assert (gap["is_current"], gap["status"]) == (1, "pending")
    assert (dark["is_current"], dark["status"]) == (0, "confirmed")


class _StubClassifier:
    name = "stub"
    version = "9"
    feature_version = FEATURE_VERSION

    def predict(self, features: Mapping[str, float]) -> Prediction:
        return Prediction("noise", {"known_vessel": 0.0, "unknown_target": 0.25, "noise": 0.75})


def test_supplied_classifier_is_used_and_recorded(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path, _messages())

    serve_batch(database, batch.batch_id, CONFIG, _StubClassifier())

    records = database.fetch_all(
        "SELECT model_name, label FROM inference_records ORDER BY model_name, raw_id"
    )
    assert [r["model_name"] for r in records] == ["rule-baseline"] * 2 + ["stub"] * 2
    assert [r["label"] for r in records][2:] == ["noise", "noise"]
    (dark,) = [e for e in _events(database) if e["event_type"] == "dark_target"]
    assert (dark["confidence"], dark["is_current"]) == (0.25, 1)


def test_mismatched_feature_version_raises(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path, _messages())
    stub = _StubClassifier()
    stub.feature_version = "other"

    with pytest.raises(RuntimeError, match="other"):
        serve_batch(database, batch.batch_id, CONFIG, stub)


def test_repeated_content_creates_no_second_event(database: Database, tmp_path: Path) -> None:
    _load(database, tmp_path, _messages())
    before = _events(database)
    extra = _ais("2026-01-01T09:00:00Z", mmsi="999000009")
    second = _load(database, tmp_path, [*_messages(), extra], "b.jsonl")

    assert _events(database) == before
    report = measure_batch(database, second.batch_id).to_report()["correlation"]
    assert report["events"] == {
        "ais_gap": 1,
        "dark_target": 1,
        "implausible_jump": 1,
        "station_degraded": 0,
    }


def test_late_rf_inside_another_batches_gap_is_not_lost(
    database: Database, tmp_path: Path
) -> None:
    _load(database, tmp_path, _gap_ais())
    assert _types(database) == []

    _load(database, tmp_path, [*_gap_ais(), _rf("RF-GAP", "2026-01-01T00:15:00Z")], "b.jsonl")

    assert _types(database) == ["dark_target"]


def test_uncorrelated_content_names_the_owner(database: Database, tmp_path: Path) -> None:
    shared = _rf("RF-1", "2026-01-01T00:00:00Z")
    first = make_batch(tmp_path, [shared], "a.jsonl")
    run_landing(database, first)
    for stage in ("normalize", "dedupe_validate"):
        run_single_stage(database, stage, first.batch_id, CONFIG)
    second = make_batch(tmp_path, [shared, _ais("2026-01-01T09:00:00Z")], "b.jsonl")

    with pytest.raises(RuntimeError, match=first.batch_id):
        run_pipeline(database, second, CONFIG)


def test_only_reconciliation_reads_ground_truth() -> None:
    for path in Path(api.pipeline.__file__).parent.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        if path.name not in ("reconcile.py", "__main__.py"):
            assert "ground_truth" not in source, path.name
        for node in ast.walk(ast.parse(source)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            assert not any(n.split(".")[0] == "simulator" for n in names), path.name


def _hb(
    minute: int, status: str = "degraded", buffered: int = 0, offset_ms: int = 0
) -> RawMessage:
    """offset_ms 為站台時鐘快轉量：回報時間隨之偏移，由 normalize 校正回真實時間。"""
    seconds = minute * 60 + offset_ms // 1000
    payload = heartbeat(
        station_id="ST-02",
        timestamp=f"2026-01-01T00:{seconds // 60:02d}:{seconds % 60:02d}Z",
        status=status,
        clock_offset_ms=offset_ms,
        buffered_records=buffered,
    )
    return message("heartbeat", payload, _RECEIVED)


def _station_events(database: Database) -> list[dict[str, Any]]:
    return database.fetch_all(
        "SELECT * FROM events WHERE event_type = 'station_degraded' ORDER BY anchor_raw_id"
    )


def _outage() -> list[RawMessage]:
    return [
        _hb(0, "online"),
        _hb(1, buffered=2),
        _hb(2, "offline", buffered=7),
        _hb(3),
        _hb(4, "online", buffered=9),
    ]


def test_station_event_needs_the_minimum_heartbeats(database: Database, tmp_path: Path) -> None:
    short = _load(database, tmp_path, [_hb(1), _hb(2), _hb(3, "online")])

    assert _station_events(database) == []
    (correlation,) = database.fetch_all("SELECT kind, candidate_count FROM correlations")
    assert (correlation["kind"], correlation["candidate_count"]) == ("station_heartbeat", 2)
    assert measure_batch(database, short.batch_id).to_report()["correlation"]["events"][
        "station_degraded"
    ] == 0


def test_station_event_fields_and_details(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path, _outage())

    (event,) = _station_events(database)

    assert (event["station_id"], event["anchor_raw_id"]) == ("ST-02", f"{batch.batch_id}:000002")
    assert (event["started_at"], event["ended_at"]) == (
        "2026-01-01T00:01:00.000Z",
        "2026-01-01T00:04:00.000Z",
    )
    assert (event["lat"], event["lon"]) == CONFIG.events.station_positions["ST-02"]
    assert (event["mmsi"], event["confidence"], event["position_uncertainty_m"]) == (
        None,
        None,
        None,
    )
    assert json.loads(event["details_json"]) == {
        "duration_s": 180.0,
        "abnormal_heartbeats": 3,
        "offline_heartbeats": 1,
        "min_heartbeats": 3,
        "max_buffered_records": 7,
        "recovered": True,
    }
    links = database.fetch_all(
        "SELECT correlation_id, role FROM event_correlations WHERE event_id = ?",
        (event["event_id"],),
    )
    assert links == [{"correlation_id": f"station:{batch.batch_id}:000002", "role": "subject"}]


def test_station_event_uses_corrected_times(database: Database, tmp_path: Path) -> None:
    _load(database, tmp_path, [_hb(minute, offset_ms=90_000) for minute in (1, 2, 3)])

    (event,) = _station_events(database)

    assert (event["started_at"], event["ended_at"]) == (
        "2026-01-01T00:01:00.000Z",
        "2026-01-01T00:03:00.000Z",
    )
    assert json.loads(event["details_json"])["recovered"] is False


def test_station_rerun_adds_nothing_and_keeps_an_obsolete_event(
    database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path, _outage())
    database.execute("UPDATE events SET status = 'confirmed'")
    events, counts = _events(database), rerun_counts(database)

    for stage in ("enrich_correlate", "serve"):
        run_single_stage(database, stage, batch.batch_id, CONFIG)
    run_pipeline(database, batch, CONFIG)

    assert _events(database) == events
    assert rerun_counts(database) == counts

    strict = replace(CONFIG, events=replace(CONFIG.events, station_min_heartbeats=4))
    serve_batch(database, batch.batch_id, strict)

    (event,) = _station_events(database)
    assert (event["is_current"], event["status"]) == (0, "confirmed")
    assert rerun_counts(database) == counts


@pytest.mark.parametrize(
    "damage",
    [
        (
            "DELETE FROM event_correlations",
            "DELETE FROM correlations WHERE kind = 'station_heartbeat'",
        ),
        ("UPDATE correlations SET is_current = 0",),
        ("UPDATE correlations SET candidate_count = 2",),
        ("UPDATE correlations SET matched_raw_id = NULL",),
    ],
    ids=["removed", "not-current", "candidate-count", "closing"],
)
def test_serve_refuses_missing_or_stale_station_correlations(
    database: Database, tmp_path: Path, damage: tuple[str, ...]
) -> None:
    batch = _load(database, tmp_path, _outage())
    events = _events(database)
    for statement in damage:
        database.execute(statement)

    with pytest.raises(StagePrerequisiteError, match="重跑 enrich_correlate"):
        serve_batch(database, batch.batch_id, CONFIG)

    assert _events(database) == events
    assert [e["is_current"] for e in events] == [1]

    run_single_stage(database, "enrich_correlate", batch.batch_id, CONFIG)
    serve_batch(database, batch.batch_id, CONFIG)
    assert [e["is_current"] for e in _station_events(database)] == [1]


def test_repeated_heartbeats_in_a_later_batch_create_no_second_event(
    database: Database, tmp_path: Path
) -> None:
    first = _load(database, tmp_path, _outage())

    _load(database, tmp_path, [*_outage(), _hb(10, "online")], "b.jsonl")

    (event,) = _station_events(database)
    assert (event["batch_id"], event["is_current"]) == (first.batch_id, 1)
    assert table_counts(database)["correlations"] == 1


def test_later_batch_reports_a_run_that_grows_past_the_threshold(
    database: Database, tmp_path: Path
) -> None:
    _load(database, tmp_path, [_hb(1)])
    assert _station_events(database) == []

    second = _load(database, tmp_path, [_hb(1), _hb(2), _hb(3)], "b.jsonl")

    (event,) = _station_events(database)
    assert (event["batch_id"], event["anchor_raw_id"]) == (
        second.batch_id,
        f"{second.batch_id}:000002",
    )
    assert event["started_at"] == "2026-01-01T00:02:00.000Z"
    assert json.loads(event["details_json"])["abnormal_heartbeats"] == 3


def test_outage_extended_by_a_later_batch_appears_once_per_batch(
    database: Database, tmp_path: Path
) -> None:
    """記錄已知限制：先前批次的事件不會延伸，後到批次另立一個事件。"""
    shared = [_hb(1), _hb(2), _hb(3)]
    first = _load(database, tmp_path, shared)
    (original,) = _station_events(database)

    second = _load(database, tmp_path, [*shared, _hb(4), _hb(5, "online")], "b.jsonl")

    events = {event["batch_id"]: event for event in _station_events(database)}
    assert events[first.batch_id] == original
    later = events[second.batch_id]
    assert later["anchor_raw_id"] == f"{second.batch_id}:000004"
    assert later["ended_at"] == "2026-01-01T00:05:00.000Z"
    assert json.loads(later["details_json"])["abnormal_heartbeats"] == 4


def _bad_hb(minute: int, status: str = "degraded") -> RawMessage:
    """buffered_records 為負值而被隔離的心跳。"""
    return _hb(minute, status, buffered=-1)


def test_quarantined_heartbeat_inside_a_run_is_not_counted(
    database: Database, tmp_path: Path
) -> None:
    _load(database, tmp_path, [_hb(1), _bad_hb(2), _hb(3), _hb(4)])

    (event,) = _station_events(database)
    assert table_counts(database)["quarantine"] == 1
    assert event["started_at"] == "2026-01-01T00:01:00.000Z"
    assert json.loads(event["details_json"])["abnormal_heartbeats"] == 3


def test_quarantined_heartbeat_can_leave_a_silence_that_splits_the_run(
    database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path, [_hb(1), _bad_hb(4), _hb(7), _hb(8), _hb(9)])

    (event,) = _station_events(database)
    assert event["anchor_raw_id"] == f"{batch.batch_id}:000003"
    counts = database.fetch_all(
        "SELECT candidate_count FROM correlations ORDER BY anchor_raw_id"
    )
    assert [row["candidate_count"] for row in counts] == [1, 3]


def test_quarantined_online_heartbeat_is_not_a_recovery(
    database: Database, tmp_path: Path
) -> None:
    _load(database, tmp_path, [_hb(1), _hb(2), _hb(3), _bad_hb(4, "online")])

    (event,) = _station_events(database)
    assert event["ended_at"] == "2026-01-01T00:03:00.000Z"
    assert json.loads(event["details_json"])["recovered"] is False


def test_shared_heartbeat_quarantined_by_its_owner_blocks_serve_elsewhere(
    database: Database, tmp_path: Path
) -> None:
    first = _load(database, tmp_path, [_hb(1)])
    second = _load(database, tmp_path, [_hb(1), _hb(2), _hb(3)], "b.jsonl")
    events = _events(database)
    assert _types(database) == ["station_degraded"]
    # ST-02 超過長度上限，只重跑第一批即僅隔離它持有的共用心跳
    strict = replace(CONFIG, text_max_length=3)
    run_single_stage(database, "dedupe_validate", first.batch_id, strict)

    with pytest.raises(StagePrerequisiteError, match="重跑 enrich_correlate"):
        serve_batch(database, second.batch_id, CONFIG)

    assert _events(database) == events


def _dispose(database: Database, event_id: str) -> list[dict[str, Any]]:
    record_disposition(
        database,
        event_id,
        DispositionRequest(
            status="confirmed", expected_status="pending", operator_role="duty_operator"
        ),
    )
    return database.fetch_all("SELECT * FROM event_dispositions ORDER BY seq")


def _assert_superseded_but_traceable(
    database: Database,
    original: dict[str, Any],
    audit: list[dict[str, Any]],
    first_payload: str,
    closing_payload: str,
) -> None:
    detail = get_event_detail(database, original["event_id"])
    assert detail is not None
    assert (detail.is_current, detail.status) == (False, "confirmed")
    assert database.fetch_all("SELECT * FROM event_dispositions ORDER BY seq") == audit
    (correlation,) = detail.correlations
    assert correlation.is_current is False
    assert correlation.anchor.raw_payload == first_payload
    assert correlation.matched is not None
    assert correlation.matched.raw_payload == closing_payload


def test_episode_that_disappears_keeps_its_event_and_trace(
    database: Database, tmp_path: Path
) -> None:
    messages = _outage()
    batch = _load(database, tmp_path, messages)
    (original,) = _station_events(database)
    audit = _dispose(database, original["event_id"])

    strict = replace(CONFIG, text_max_length=3)
    for stage in ("dedupe_validate", "enrich_correlate", "serve"):
        run_single_stage(database, stage, batch.batch_id, strict)

    assert _types(database) == []
    _assert_superseded_but_traceable(
        database, original, audit, messages[1].payload, messages[4].payload
    )


def test_episode_with_a_new_anchor_keeps_the_old_event_and_trace(
    database: Database, tmp_path: Path
) -> None:
    messages = [_hb(1), _hb(5), _hb(6), _hb(7)]
    batch = make_batch(tmp_path, messages)
    narrow = replace(CONFIG, enrichment=replace(CONFIG.enrichment, heartbeat_silence_s=120))
    run_pipeline(database, batch, narrow)
    (original,) = _station_events(database)
    assert original["anchor_raw_id"] == f"{batch.batch_id}:000002"
    audit = _dispose(database, original["event_id"])

    # 放寬靜默上限後併入更早的心跳，原錨點不再代表任何一段期間
    for stage in ("enrich_correlate", "serve"):
        run_single_stage(database, stage, batch.batch_id, CONFIG)

    (current,) = [e for e in _station_events(database) if e["is_current"]]
    assert current["anchor_raw_id"] == f"{batch.batch_id}:000001"
    assert current["status"] == "pending"
    assert current["event_id"] != original["event_id"]
    _assert_superseded_but_traceable(
        database, original, audit, messages[1].payload, messages[3].payload
    )


def test_clock_offset_starting_midway_does_not_split_the_episode(
    database: Database, tmp_path: Path
) -> None:
    _load(database, tmp_path, [_hb(1), _hb(2), _hb(6, offset_ms=90_000)])

    reported = database.fetch_all(
        "SELECT reported_time FROM normalized_messages ORDER BY raw_id"
    )
    # 回報時間相隔 330 秒超過靜默上限，校正後僅 240 秒
    assert [row["reported_time"] for row in reported][1:] == [
        "2026-01-01T00:02:00.000Z",
        "2026-01-01T00:07:30.000Z",
    ]
    (event,) = _station_events(database)
    assert event["ended_at"] == "2026-01-01T00:06:00.000Z"
    assert json.loads(event["details_json"])["abnormal_heartbeats"] == 3
