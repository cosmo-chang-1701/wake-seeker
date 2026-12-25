import ast
import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import api.pipeline
from api.db import Database
from api.pipeline import serve
from api.pipeline.classifier import Prediction
from api.pipeline.config import load_pipeline_config
from api.pipeline.features import FEATURE_VERSION
from api.pipeline.messages import RawBatch, RawMessage
from api.pipeline.quality import measure_batch
from api.pipeline.runner import run_landing, run_pipeline, run_single_stage
from api.pipeline.serve import serve_batch
from api.tests.factories import ais, make_batch, message, rf, table_counts

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T00:00:05.000Z"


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
    assert report["events"] == {"ais_gap": 1, "dark_target": 1, "implausible_jump": 1}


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
    events, counts = _events(database), table_counts(database)

    run_pipeline(database, batch, CONFIG)

    assert _events(database) == events
    assert table_counts(database) == counts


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
    assert report["events"] == {"ais_gap": 1, "dark_target": 1, "implausible_jump": 1}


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
