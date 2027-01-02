import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline import quality
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch
from api.pipeline.quality import METRICS, measure_batch
from api.pipeline.reconcile import build_report
from api.pipeline.runner import run_landing, run_pipeline, run_single_stage
from api.routes.quality import get_ground_truth_dir
from api.tests.factories import ais, heartbeat, make_batch, message, rf

CONFIG = load_pipeline_config()
_URL = "/api/quality/report"
_RECEIVED = "2026-01-01T00:03:05.000Z"


def _batch(tmp_path: Path) -> RawBatch:
    return make_batch(
        tmp_path,
        [
            message("heartbeat", heartbeat(), _RECEIVED),
            message("ais", ais(), _RECEIVED),
            message("ais", ais(), _RECEIVED),
            message("rf", rf(), _RECEIVED),
        ],
    )


@pytest.fixture
def truth_dir(client: TestClient, tmp_path: Path) -> Path:
    directory = tmp_path / "truth"
    directory.mkdir()
    app = client.app
    assert isinstance(app, FastAPI)
    app.dependency_overrides[get_ground_truth_dir] = lambda: directory
    return directory


def _truth(database: Database, batch: RawBatch) -> dict[str, Any]:
    measured = measure_batch(database, batch.batch_id)
    return {
        "seed": 7,
        "raw_sha256": batch.content_sha256,
        "counts": {name: source.counts for name, source in measured.sources.items()},
        "members": {
            name: {
                metric: dict(source.members[metric])
                if metric == "duplicate"
                else list(source.members[metric].elements())
                for metric in METRICS
                if metric != "received"
            }
            for name, source in measured.sources.items()
        },
        "injections": {"ais_gap": [], "dark_target": [], "implausible_jump": []},
    }


def _assert_same_as_build_report(
    client: TestClient, database: Database, batch_id: str, directory: Path
) -> dict[str, Any]:
    response = client.get(_URL, params={"batch_id": batch_id})

    assert response.status_code == 200
    assert response.json() == build_report(database, batch_id, directory)
    return response.json()


def test_report_matches_build_report_with_correlation(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    batch = _batch(tmp_path)
    run_pipeline(database, batch, CONFIG)

    report = _assert_same_as_build_report(client, database, batch.batch_id, truth_dir)
    assert report["correlation"]["status"] == "available"
    assert report["reconciliation"]["status"] == "no_ground_truth"

    (truth_dir / "truth.json").write_text(json.dumps(_truth(database, batch)), encoding="utf-8")
    report = _assert_same_as_build_report(client, database, batch.batch_id, truth_dir)
    assert report["reconciliation"]["status"] == "matched"
    assert report["reconciliation"]["items"]
    assert report["reconciliation"]["events"]


def test_report_matches_build_report_without_correlation(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    batch = _batch(tmp_path)
    run_landing(database, batch)
    run_single_stage(database, "normalize", batch.batch_id, CONFIG)
    run_single_stage(database, "dedupe_validate", batch.batch_id, CONFIG)

    report = _assert_same_as_build_report(client, database, batch.batch_id, truth_dir)

    assert report["correlation"]["status"] == "not_available"
    assert set(report["correlation"]) == {"status", "success_rate", "reason"}


@pytest.mark.parametrize("broken", [{"counts": {}}, {"seed": "not-a-number"}])
def test_invalid_ground_truth_is_reported(
    client: TestClient,
    database: Database,
    tmp_path: Path,
    truth_dir: Path,
    broken: dict[str, Any],
) -> None:
    batch = _batch(tmp_path)
    run_pipeline(database, batch, CONFIG)
    document = _truth(database, batch) | broken
    (truth_dir / "truth.json").write_text(json.dumps(document), encoding="utf-8")

    response = client.get(_URL, params={"batch_id": batch.batch_id})

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "ground_truth_invalid"
    assert str(tmp_path) not in response.text


def test_internal_value_error_is_not_blamed_on_ground_truth(
    client: TestClient,
    database: Database,
    tmp_path: Path,
    truth_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batch = _batch(tmp_path)
    run_pipeline(database, batch, CONFIG)

    def explode(*args: object) -> None:
        raise ValueError("統計程式錯誤")

    monkeypatch.setattr(quality, "_measure_source", explode)
    response = client.get(_URL, params={"batch_id": batch.batch_id})

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"


@pytest.mark.parametrize(
    ("params", "status_code", "code"),
    [
        ({"batch_id": "batch-0000000000000000"}, 404, "batch_not_found"),
        ({"batch_id": "batch-nope"}, 422, "invalid_request"),
        ({}, 422, "invalid_request"),
    ],
)
def test_report_request_errors(
    client: TestClient, params: dict[str, str], status_code: int, code: str
) -> None:
    response = client.get(_URL, params=params)

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code


def test_landed_only_batch_is_a_prerequisite_error(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _batch(tmp_path)
    run_landing(database, batch)

    response = client.get(_URL, params={"batch_id": batch.batch_id})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "stage_prerequisite"


def test_station_correlations_missing_after_upgrade_are_not_available(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    degraded = message("heartbeat", heartbeat(status="degraded"), _RECEIVED)
    first = make_batch(tmp_path, [degraded], "first.jsonl")
    second = make_batch(tmp_path, [degraded, message("ais", ais(), _RECEIVED)], "second.jsonl")
    run_pipeline(database, first, CONFIG)
    run_pipeline(database, second, CONFIG)
    # 升級前的資料庫：階段紀錄皆成功，但沒有任何站台關聯
    database.execute("DELETE FROM correlations WHERE kind = 'station_heartbeat'")

    for batch in (first, second):
        report = _assert_same_as_build_report(client, database, batch.batch_id, truth_dir)
        assert report["correlation"]["status"] == "not_available"
        assert f"批次 {first.batch_id} 依序執行 enrich_correlate 與 serve" in report["correlation"]["reason"]

    run_single_stage(database, "enrich_correlate", first.batch_id, CONFIG)
    run_single_stage(database, "serve", first.batch_id, CONFIG)

    report = _assert_same_as_build_report(client, database, first.batch_id, truth_dir)
    assert report["correlation"]["status"] == "available"


def test_station_count_waits_for_serve_on_the_owner_batch(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    outage = [
        message(
            "heartbeat",
            heartbeat(timestamp=f"2026-01-01T00:0{minute}:00Z", status="degraded"),
            _RECEIVED,
        )
        for minute in (1, 2, 3)
    ]
    first = make_batch(tmp_path, outage, "first.jsonl")
    second = make_batch(tmp_path, [*outage, message("ais", ais(), _RECEIVED)], "second.jsonl")
    run_pipeline(database, first, CONFIG)
    run_pipeline(database, second, CONFIG)
    # 升級前的資料庫：沒有任何站台關聯與事件
    database.execute("DELETE FROM event_correlations")
    database.execute("DELETE FROM events")
    database.execute("DELETE FROM correlations WHERE kind = 'station_heartbeat'")

    run_single_stage(database, "enrich_correlate", first.batch_id, CONFIG)

    report = _assert_same_as_build_report(client, database, second.batch_id, truth_dir)
    assert report["correlation"]["status"] == "not_available"
    reason = report["correlation"]["reason"]
    assert f"批次 {first.batch_id}" in reason
    assert "重跑過 enrich_correlate，請先重跑 serve" in reason

    run_single_stage(database, "serve", first.batch_id, CONFIG)

    for batch in (first, second):
        report = _assert_same_as_build_report(client, database, batch.batch_id, truth_dir)
        assert report["correlation"]["status"] == "available"
        assert report["correlation"]["events"]["station_degraded"] == 1


def test_reason_names_the_broken_stage_of_the_owner_batch(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    degraded = message("heartbeat", heartbeat(status="degraded"), _RECEIVED)
    first = make_batch(tmp_path, [degraded], "first.jsonl")
    second = make_batch(tmp_path, [degraded, message("ais", ais(), _RECEIVED)], "second.jsonl")
    run_pipeline(database, first, CONFIG)
    run_pipeline(database, second, CONFIG)
    run_single_stage(database, "normalize", first.batch_id, CONFIG)

    report = _assert_same_as_build_report(client, database, second.batch_id, truth_dir)

    assert report["correlation"]["status"] == "not_available"
    reason = report["correlation"]["reason"]
    assert f"批次 {first.batch_id}" in reason
    assert "請先重跑 dedupe_validate" in reason
    assert "無法產生品質報告" not in reason
