from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline import landing, runner
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch
from api.pipeline.runner import rerun_batch, run_landing, run_single_stage
from api.schemas.pipeline import ProcessingStage
from api.tests.factories import ais, heartbeat, make_batch, message, rf

_BATCHES = "/api/batches"
_RECEIVED = "2026-01-01T00:00:05.000Z"
_STAGES = ["landing", "normalize", "dedupe_validate", "enrich_correlate", "serve"]
_VALUES = ["input_count", "output_count", "new_count", "duration_ms", "finished_at"]


def _batch(directory: Path, name: str = "batch.jsonl", mmsi: str = "999000001") -> RawBatch:
    return make_batch(
        directory,
        [
            message("heartbeat", heartbeat(), _RECEIVED),
            message("ais", ais(mmsi=mmsi), _RECEIVED),
            message("rf", rf(), _RECEIVED),
        ],
        name,
    )


@pytest.fixture
def batch(database: Database, tmp_path: Path) -> RawBatch:
    """只完成落地的批次。"""
    landed = _batch(tmp_path)
    run_landing(database, landed)
    return landed


def _rerun(database: Database, batch_id: str, stage: ProcessingStage) -> None:
    run_single_stage(database, stage, batch_id, load_pipeline_config())


def _items(client: TestClient) -> list[dict[str, Any]]:
    response = client.get(_BATCHES)
    assert response.status_code == 200
    return response.json()["items"]


def _states(item: dict[str, Any]) -> list[str]:
    return [stage["state"] for stage in item["stages"]]


def test_empty_database(client: TestClient) -> None:
    response = client.get(_BATCHES)

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0}


def test_landed_only_batch(client: TestClient, batch: RawBatch) -> None:
    (item,) = _items(client)

    assert item["batch_id"] == batch.batch_id
    assert item["source_name"] == "batch.jsonl"
    assert item["message_count"] == 3
    assert item["landed_at"]
    assert [stage["stage"] for stage in item["stages"]] == _STAGES
    assert _states(item) == ["success", *["not_run"] * 4]
    assert all(item["stages"][0][name] is not None for name in _VALUES)
    for stage in item["stages"][1:]:
        assert [stage[name] for name in _VALUES] == [None] * len(_VALUES)


def test_full_run_reports_recorded_values(
    client: TestClient, database: Database, batch: RawBatch
) -> None:
    rerun_batch(database, batch.batch_id, load_pipeline_config())

    (item,) = _items(client)

    assert _states(item) == ["success"] * 5
    recorded = {
        row["stage"]: row
        for row in database.fetch_all(
            "SELECT stage, input_count, output_count, new_count, duration_ms, finished_at"
            " FROM pipeline_runs"
        )
    }
    for stage in item["stages"]:
        assert {name: stage[name] for name in _VALUES} == {
            name: recorded[stage["stage"]][name] for name in _VALUES
        }


def test_upstream_rerun_marks_later_stages_stale(
    client: TestClient, database: Database, batch: RawBatch
) -> None:
    rerun_batch(database, batch.batch_id, load_pipeline_config())

    _rerun(database, batch.batch_id, "normalize")
    assert _states(_items(client)[0]) == ["success", "success", "stale", "stale", "stale"]

    _rerun(database, batch.batch_id, "dedupe_validate")
    assert _states(_items(client)[0]) == ["success", "success", "success", "stale", "stale"]

    _rerun(database, batch.batch_id, "enrich_correlate")
    _rerun(database, batch.batch_id, "serve")
    assert _states(_items(client)[0]) == ["success"] * 5


def test_relanding_keeps_stages_current(
    client: TestClient, database: Database, batch: RawBatch
) -> None:
    rerun_batch(database, batch.batch_id, load_pipeline_config())

    run_landing(database, batch)

    assert _states(_items(client)[0]) == ["success"] * 5


def test_latest_failure_wins_over_earlier_success(
    client: TestClient,
    database: Database,
    batch: RawBatch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rerun_batch(database, batch.batch_id, load_pipeline_config())

    def explode(*args: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(runner, "dedupe_and_validate_batch", explode)
    with pytest.raises(RuntimeError):
        _rerun(database, batch.batch_id, "dedupe_validate")

    assert _states(_items(client)[0]) == ["success", "success", "failed", "stale", "stale"]


def test_batches_are_newest_first_paged_and_independent(
    client: TestClient, database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    older = _batch(tmp_path, "older.jsonl", mmsi="999000002")
    newer = _batch(tmp_path, "newer.jsonl")
    # 兩個排序鍵須指向相反順序，否則拿掉 landed_at 排序仍會通過
    assert older.batch_id < newer.batch_id
    # 固定落地時間，避免兩次落地落在同一毫秒而改由 batch_id 決定順序
    for landed, landed_at in ((older, "2026-01-01"), (newer, "2026-01-02")):
        monkeypatch.setattr(landing, "now_text", lambda at=landed_at: f"{at}T00:00:00.000Z")
        run_landing(database, landed)
    rerun_batch(database, older.batch_id, load_pipeline_config())
    _rerun(database, newer.batch_id, "normalize")

    first, second = _items(client)

    assert [first["batch_id"], second["batch_id"]] == [newer.batch_id, older.batch_id]
    assert _states(first) == ["success", "success", "not_run", "not_run", "not_run"]
    assert _states(second) == ["success"] * 5
    paged = client.get(_BATCHES, params={"limit": 1, "offset": 1}).json()
    assert paged == {"items": [second], "total": 2}
    beyond = client.get(_BATCHES, params={"offset": 2**63 - 1}).json()
    assert beyond == {"items": [], "total": 2}


def test_same_landing_time_orders_by_batch_id(
    client: TestClient, database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(landing, "now_text", lambda: "2026-01-01T00:00:00.000Z")
    batches = [_batch(tmp_path, f"{mmsi}.jsonl", mmsi) for mmsi in ("999000001", "999000002")]
    for landed in sorted(batches, key=lambda item: item.batch_id, reverse=True):
        run_landing(database, landed)

    listed = [item["batch_id"] for item in _items(client)]

    assert listed == sorted(item.batch_id for item in batches)


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 201}, {"offset": -1}, {"offset": 2**63}]
)
def test_validates_parameters(client: TestClient, params: dict[str, int]) -> None:
    response = client.get(_BATCHES, params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
