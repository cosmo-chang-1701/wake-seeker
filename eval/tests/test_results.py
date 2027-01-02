"""以手寫小批次驗證由資料庫組出評分結果。"""

from collections.abc import Iterator
from pathlib import Path

import pytest

from api.db import Database, apply_migrations, connect
from api.pipeline.config import load_pipeline_config
from api.pipeline.runner import run_pipeline
from api.tests.factories import ais, heartbeat, make_batch, message, rf
from eval.metrics import PlacementRecall, SeedResult
from eval.results import collect_result

_NO_INJECTIONS = {"injections": {"dark_target": [], "ais_gap": [], "implausible_jump": []}}


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Database]:
    opened = connect(f"sqlite:///{tmp_path / 'results.db'}")
    try:
        apply_migrations(opened)
        yield opened
    finally:
        opened.close()


def test_event_without_links_is_untraceable(database: Database, tmp_path: Path) -> None:
    detections = [
        message(
            "rf",
            rf(event_id=event_id, timestamp=timestamp, signal_strength_dbm=-70.0),
            "2026-01-01T06:00:00.000Z",
        )
        for event_id, timestamp in (
            ("RF-1", "2026-01-01T00:00:00Z"),
            ("RF-2", "2026-01-01T05:00:00Z"),
        )
    ]
    batch = make_batch(tmp_path, detections)
    run_pipeline(database, batch, load_pipeline_config())

    def untraceable() -> int:
        result = collect_result(database, batch.batch_id, 1, _NO_INJECTIONS, 0.5)
        return result.untraceable_events

    assert untraceable() == 0
    events = database.fetch_all("SELECT event_id FROM events ORDER BY event_id")
    assert len(events) == 2
    with database.transaction():
        database.execute(
            "DELETE FROM event_correlations WHERE event_id = ?", (events[0]["event_id"],)
        )

    assert untraceable() == 1


def test_gap_without_evidence_links_is_untraceable(database: Database, tmp_path: Path) -> None:
    received_at = "2026-01-01T06:00:00.000Z"
    messages = [
        message("ais", ais(timestamp="2026-01-01T00:00:00Z"), received_at),
        message("ais", ais(timestamp="2026-01-01T00:31:00Z"), received_at),
        message("rf", rf(timestamp="2026-01-01T00:15:00Z"), received_at),
    ]
    batch = make_batch(tmp_path, messages)
    run_pipeline(database, batch, load_pipeline_config())

    def untraceable() -> int:
        result = collect_result(database, batch.batch_id, 1, _NO_INJECTIONS, 0.5)
        return result.untraceable_events

    assert database.fetch_all("SELECT event_type FROM events") == [{"event_type": "ais_gap"}]
    assert untraceable() == 0
    with database.transaction():
        database.execute("DELETE FROM event_correlations WHERE role = 'evidence'")

    assert untraceable() == 1


def test_station_events_are_matched_by_station_and_time(
    database: Database, tmp_path: Path
) -> None:
    beats = [
        message(
            "heartbeat",
            heartbeat(timestamp=f"2026-01-01T{clock}:00Z", status=status),
            "2026-01-01T06:00:00.000Z",
        )
        for hour in ("00", "02")
        for clock, status in (
            (f"{hour}:00", "degraded"),
            (f"{hour}:01", "degraded"),
            (f"{hour}:02", "degraded"),
            (f"{hour}:03", "online"),
        )
    ]
    batch = make_batch(tmp_path, beats)
    run_pipeline(database, batch, load_pipeline_config())

    def counts(*outages: tuple[str, str, str]) -> tuple[int, int, int]:
        labels = [
            {
                "station_id": station_id,
                "start": f"2026-01-01T{start}:00Z",
                "end": f"2026-01-01T{end}:00Z",
            }
            for station_id, start, end in outages
        ]
        truth = {"injections": _NO_INJECTIONS["injections"] | {"station_degraded": labels}}
        score = collect_result(database, batch.batch_id, 1, truth, 0.5).scores[
            "station_degraded"
        ]
        return score.tp, score.fp, score.fn

    first, second = ("ST-1", "00:00", "00:03"), ("ST-1", "02:00", "02:03")
    assert counts(first, second) == (2, 0, 0)
    assert counts(first, ("ST-2", "02:00", "02:03")) == (1, 1, 1)
    assert counts(first, ("ST-1", "02:02", "02:10")) == (1, 1, 1)


def test_placement_section_needs_placement_labels(database: Database, tmp_path: Path) -> None:
    detections = [
        message(
            "rf",
            rf(event_id="RF-1", timestamp="2026-01-01T00:00:00Z", signal_strength_dbm=-70.0),
            "2026-01-01T06:00:00.000Z",
        )
    ]
    batch = make_batch(tmp_path, detections)
    run_pipeline(database, batch, load_pipeline_config())

    def collect(*targets: dict[str, object]) -> SeedResult:
        truth = {"injections": _NO_INJECTIONS["injections"] | {"dark_target": list(targets)}}
        return collect_result(database, batch.batch_id, 1, truth, 0.5)

    lane = {"placement": "lane", "rf_event_ids": ["RF-1"]}
    near = {"placement": "near_vessel", "rf_event_ids": ["RF-2"]}
    labelled = collect(lane, near)
    assert labelled.dark_target_by_placement == {
        "lane": PlacementRecall(1, 0),
        "near_vessel": PlacementRecall(0, 1),
    }

    for targets in (
        ({"rf_event_ids": ["RF-1"]}, {"rf_event_ids": ["RF-2"]}),
        (lane, {"rf_event_ids": ["RF-2"]}),
    ):
        unlabelled = collect(*targets)
        assert unlabelled.dark_target_by_placement == {}
        assert unlabelled.scores["dark_target"] == labelled.scores["dark_target"]
        assert (unlabelled.scores["dark_target"].tp, unlabelled.scores["dark_target"].fn) == (1, 1)
