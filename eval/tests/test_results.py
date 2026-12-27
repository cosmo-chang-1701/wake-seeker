"""以手寫小批次驗證由資料庫組出評分結果。"""

from collections.abc import Iterator
from pathlib import Path

import pytest

from api.db import Database, apply_migrations, connect
from api.pipeline.config import load_pipeline_config
from api.pipeline.runner import run_pipeline
from api.tests.factories import make_batch, message, rf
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
