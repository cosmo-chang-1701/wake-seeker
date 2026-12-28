import json
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from api.db import Database, apply_migrations, connect
from api.pipeline import enrich_correlate
from api.pipeline.config import load_pipeline_config
from api.pipeline.enrich_correlate import enrich_correlate_batch
from api.pipeline.messages import RawBatch, RawMessage, read_batch_file
from api.pipeline.runner import run_pipeline, run_single_stage
from api.tests.factories import ais, heartbeat, make_batch, message, rf
from simulator.output import write_batch
from simulator.scenario import build_scenario

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T00:00:05.000Z"
_TABLES = {
    "correlations": "correlation_id",
    "ais_enrichments": "raw_id",
    "rf_enrichments": "raw_id",
    "features": "raw_id",
}


def _snapshot(database: Database) -> dict[str, list[dict[str, Any]]]:
    return {
        table: database.fetch_all(f"SELECT * FROM {table} ORDER BY {key}")
        for table, key in _TABLES.items()
    }


def _messages() -> list[RawMessage]:
    """一艘船 31 分鐘後才再回報（中斷），首筆 AIS 與一筆 RF 同時同地。"""
    return [
        message("ais", ais(), _RECEIVED),
        message("ais", ais(timestamp="2026-01-01T00:31:00Z"), _RECEIVED),
        message("rf", rf(fingerprint_id="F"), _RECEIVED),
        message("rf", rf(event_id="RF-2", timestamp="2026-01-01T05:00:00Z"), _RECEIVED),
    ]


def _load(database: Database, tmp_path: Path, messages: list[RawMessage], name: str) -> RawBatch:
    batch = make_batch(tmp_path, messages, name)
    run_pipeline(database, batch, CONFIG)
    return batch


def test_writes_rows_for_detections_and_track_breaks(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path, _messages(), "a.jsonl")
    ids = [f"{batch.batch_id}:{n:06d}" for n in range(1, 5)]

    rows = {row["correlation_id"]: row for row in _snapshot(database)["correlations"]}

    assert set(rows) == {f"rf:{ids[2]}", f"rf:{ids[3]}", f"track:{ids[1]}"}
    matched = rows[f"rf:{ids[2]}"]
    assert (matched["status"], matched["matched_raw_id"]) == ("matched", ids[0])
    assert (matched["mmsi"], matched["time_delta_ms"], matched["gate_m"]) == ("999000001", 0, 375.0)
    assert set(json.loads(matched["components_json"])) == {
        "spatial",
        "temporal",
        "fingerprint",
        "course",
    }
    unmatched = rows[f"rf:{ids[3]}"]
    assert (unmatched["status"], unmatched["components_json"]) == ("unmatched", "{}")
    assert unmatched["gate_m"] == 375.0
    for column in ("matched_raw_id", "mmsi", "time_delta_ms", "distance_m", "confidence"):
        assert unmatched[column] is None
    assert unmatched["confidence_level"] is None
    track = rows[f"track:{ids[1]}"]
    assert (track["kind"], track["matched_raw_id"], track["status"]) == (
        "ais_track",
        ids[0],
        "matched",
    )
    assert (track["time_delta_ms"], track["candidate_count"]) == (-31 * 60_000, 1)
    assert (track["mmsi"], track["confidence"], track["gate_m"]) == (None, None, None)


def test_rerun_is_identical(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path, _messages(), "a.jsonl")
    before = _snapshot(database)

    counts = enrich_correlate_batch(database, batch.batch_id, CONFIG)

    assert (counts.input_count, counts.output_count, counts.new_count) == (4, 3, 0)
    assert _snapshot(database) == before


def test_quarantined_on_rerun_is_no_longer_current(
    database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path, _messages(), "a.jsonl")
    moved = f"{batch.batch_id}:000003"
    # 模擬規則收緊：所有 RF 於重跑時改判為不合格
    strict = replace(CONFIG, freq_mhz_min_exclusive=1000.0)
    run_single_stage(database, "dedupe_validate", batch.batch_id, strict)

    result = run_single_stage(database, "enrich_correlate", batch.batch_id, strict)

    snapshot = _snapshot(database)
    current = {r["correlation_id"]: r["is_current"] for r in snapshot["correlations"]}
    assert current[f"rf:{moved}"] == 0
    assert result.stages[0].counts.output_count == 1
    assert result.stages[0].counts.new_count == 0
    assert snapshot["rf_enrichments"] == []
    assert snapshot["features"] == []


def test_failure_midway_rolls_back_and_can_rerun(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = _load(database, tmp_path, _messages(), "a.jsonl")
    before = _snapshot(database)

    def explode(*args: object) -> None:
        raise RuntimeError("中途失敗")

    with monkeypatch.context() as patched:
        patched.setattr(enrich_correlate, "_write_features", explode)
        with pytest.raises(RuntimeError, match="中途失敗"):
            run_single_stage(database, "enrich_correlate", batch.batch_id, CONFIG)
    assert _snapshot(database) == before

    run_single_stage(database, "enrich_correlate", batch.batch_id, CONFIG)
    assert _snapshot(database) == before


def test_requires_dedupe_after_normalize(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path, _messages(), "a.jsonl")
    run_single_stage(database, "normalize", batch.batch_id, CONFIG)

    with pytest.raises(RuntimeError, match="重跑 dedupe_validate"):
        enrich_correlate_batch(database, batch.batch_id, CONFIG)

    run_single_stage(database, "dedupe_validate", batch.batch_id, CONFIG)
    enrich_correlate_batch(database, batch.batch_id, CONFIG)


def _owned(database: Database, batch_id: str) -> dict[str, list[dict[str, Any]]]:
    return {
        table: database.fetch_all(
            f"SELECT * FROM {table} WHERE batch_id = ? ORDER BY {key}", (batch_id,)
        )
        for table, key in _TABLES.items()
    }


def test_later_batch_matches_ais_owned_by_earlier_batch(
    database: Database, tmp_path: Path
) -> None:
    shared_ais = message("ais", ais(), _RECEIVED)
    shared_rf = message("rf", rf(fingerprint_id="F"), _RECEIVED)
    first = _load(
        database,
        tmp_path,
        [message("heartbeat", heartbeat(), _RECEIVED), shared_ais, shared_rf],
        "a.jsonl",
    )
    first_rows = _owned(database, first.batch_id)
    assert [r["fingerprint_support"] for r in first_rows["correlations"]] == [0]
    assert len(first_rows["rf_enrichments"]) == len(first_rows["features"]) == 1

    # 若後到批次誤寫共用的偵測，其指紋歷史票數會由 0 變 1
    new_rf = message(
        "rf",
        rf(event_id="RF-2", timestamp="2026-01-01T00:00:30Z", fingerprint_id="F"),
        _RECEIVED,
    )
    second = _load(database, tmp_path, [shared_ais, shared_rf, new_rf], "b.jsonl")

    assert _owned(database, first.batch_id) == first_rows
    second_rows = _owned(database, second.batch_id)
    new_id = f"{second.batch_id}:000003"
    assert [r["correlation_id"] for r in second_rows["correlations"]] == [f"rf:{new_id}"]
    row = second_rows["correlations"][0]
    assert (row["status"], row["matched_raw_id"]) == ("matched", f"{first.batch_id}:000002")
    assert row["fingerprint_support"] == 1
    assert [r["raw_id"] for r in second_rows["rf_enrichments"]] == [new_id]
    assert [r["raw_id"] for r in second_rows["features"]] == [new_id]
    assert second_rows["ais_enrichments"] == []


@pytest.fixture(scope="module", params=[7, 42])
def full_batch(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[int, Database, str]]:
    """完整批次僅用 SQLite：在 PostgreSQL 上太慢。"""
    seed: int = request.param
    root = tmp_path_factory.mktemp(f"full-{seed}")
    write_batch(seed, root / "raw", root / "truth")
    batch = read_batch_file(root / "raw" / f"seed-{seed}.jsonl")
    database = connect(f"sqlite:///{root / 'full.db'}")
    try:
        apply_migrations(database)
        run_pipeline(database, batch, CONFIG)
        yield seed, database, batch.batch_id
    finally:
        database.close()


def test_full_batch_matches_the_emitting_vessel(
    full_batch: tuple[int, Database, str]
) -> None:
    seed, database, batch_id = full_batch
    emitters = {
        m.payload["event_id"]: m.emitter
        for m in build_scenario(seed).messages
        if m.source == "rf"
    }
    rows = database.fetch_all(
        "SELECT d.detection_id, c.status, c.mmsi FROM correlations c"
        " JOIN rf_detections d ON d.raw_id = c.anchor_raw_id"
        " WHERE c.batch_id = ? AND c.kind = 'rf_ais' AND c.is_current = 1",
        (batch_id,),
    )
    matched = [row for row in rows if row["status"] == "matched"]
    correct = [row for row in matched if row["mmsi"] == emitters[row["detection_id"]]]

    started = time.monotonic()
    counts = enrich_correlate_batch(database, batch_id, CONFIG)
    seconds = time.monotonic() - started

    print(
        f"seed {seed}: matched {len(matched)}/{len(rows)} = {len(matched) / len(rows):.4f},"
        f" correct {len(correct)}/{len(matched)} = {len(correct) / len(matched):.4f},"
        f" stage {seconds:.2f} s, input {counts.input_count}"
    )
    assert counts.new_count == 0
    assert len(matched) >= 0.95 * len(rows)
    assert len(correct) >= 0.95 * len(matched)


def _heartbeat(minute: int, status: str, station_id: str = "ST-01") -> RawMessage:
    payload = heartbeat(
        station_id=station_id, timestamp=f"2026-01-01T00:{minute:02d}:00Z", status=status
    )
    return message("heartbeat", payload, _RECEIVED)


def test_writes_one_correlation_per_station_episode(database: Database, tmp_path: Path) -> None:
    messages = [
        _heartbeat(0, "online"),
        _heartbeat(1, "degraded"),
        _heartbeat(2, "offline"),
        _heartbeat(3, "online"),
        _heartbeat(1, "degraded", "ST-02"),
    ]
    batch = _load(database, tmp_path, messages, "a.jsonl")
    ids = [f"{batch.batch_id}:{n:06d}" for n in range(1, 6)]
    before = _snapshot(database)

    counts = enrich_correlate_batch(database, batch.batch_id, CONFIG)

    assert (counts.input_count, counts.output_count, counts.new_count) == (5, 2, 0)
    assert _snapshot(database) == before
    rows = {row["correlation_id"]: row for row in before["correlations"]}
    assert set(rows) == {f"station:{ids[1]}", f"station:{ids[4]}"}
    recovered = rows[f"station:{ids[1]}"]
    assert (recovered["kind"], recovered["status"]) == ("station_heartbeat", "matched")
    assert (recovered["anchor_raw_id"], recovered["matched_raw_id"]) == (ids[1], ids[3])
    assert (recovered["candidate_count"], recovered["time_delta_ms"]) == (2, 120_000)
    assert (recovered["components_json"], recovered["fingerprint_support"]) == ("{}", 0)
    for column in (
        "mmsi",
        "distance_m",
        "gate_m",
        "confidence",
        "confidence_level",
        "fingerprint_mmsi",
        "fingerprint_share",
    ):
        assert recovered[column] is None
    lone = rows[f"station:{ids[4]}"]
    assert (lone["status"], lone["candidate_count"]) == ("unmatched", 1)
    assert (lone["matched_raw_id"], lone["time_delta_ms"]) == (None, None)
