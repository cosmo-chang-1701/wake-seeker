from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.runner import run_landing, run_pipeline, run_single_stage
from api.tests.factories import ais, make_batch, message, rf

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T06:00:00.000Z"


@pytest.fixture(scope="module", autouse=True)
def loaded(module_database: Database, tmp_path_factory: pytest.TempPathFactory) -> None:
    directory = tmp_path_factory.mktemp("batches")
    correlated = make_batch(
        directory,
        [
            message("ais", ais(), _RECEIVED),
            message("rf", rf(fingerprint_id="F"), _RECEIVED),
            message("rf", rf(event_id="RF-2", timestamp="2026-01-01T05:00:00Z"), _RECEIVED),
        ],
        "correlated.jsonl",
    )
    run_pipeline(module_database, correlated, CONFIG)
    # 只做到驗證去重：偵測已存在，但沒有關聯
    pending = make_batch(
        directory,
        [message("rf", rf(event_id="RF-3", timestamp="2026-01-01T02:00:00Z"), _RECEIVED)],
        "pending.jsonl",
    )
    run_landing(module_database, pending)
    run_single_stage(module_database, "normalize", pending.batch_id, CONFIG)
    run_single_stage(module_database, "dedupe_validate", pending.batch_id, CONFIG)


def _list(client: TestClient, **params: str | int) -> tuple[list[str], int, list[dict[str, Any]]]:
    response = client.get("/api/detections", params=params)
    assert response.status_code == 200
    body = response.json()
    return [item["detection_id"] for item in body["items"]], body["total"], body["items"]


def test_lists_newest_first_with_correlation_fields(module_client: TestClient) -> None:
    ids, total, items = _list(module_client)

    assert (ids, total) == (["RF-2", "RF-3", "RF-1"], 3)
    unmatched, pending, matched = items
    assert (matched["correlation_status"], matched["mmsi"]) == ("matched", "999000001")
    assert isinstance(matched["confidence"], float)
    assert matched["confidence_level"] in ("high", "medium", "low")
    assert matched["fingerprint_id"] == "F"
    assert matched["event_time"] == "2026-01-01T00:00:00.000Z"
    assert isinstance(matched["late_arrival"], bool)
    assert unmatched["correlation_status"] == "unmatched"
    assert pending["correlation_status"] is None
    for item in (unmatched, pending):
        assert item["mmsi"] is item["confidence"] is item["confidence_level"] is None
        assert item["fingerprint_id"] is None


@pytest.mark.parametrize(
    ("params", "expected_ids", "expected_total"),
    [
        ({"correlation_status": "matched"}, ["RF-1"], 1),
        ({"correlation_status": "unmatched"}, ["RF-2"], 1),
        ({"limit": 1}, ["RF-2"], 3),
        ({"limit": 1, "offset": 1}, ["RF-3"], 3),
        ({"offset": 3}, [], 3),
        ({"from": "2026-01-01T02:00:00Z", "to": "2026-01-01T05:00:00Z"}, ["RF-2", "RF-3"], 2),
        ({"to": "2026-01-01T10:00:00+08:00"}, ["RF-3", "RF-1"], 2),
    ],
)
def test_filters_and_pages(
    module_client: TestClient,
    params: dict[str, str | int],
    expected_ids: list[str],
    expected_total: int,
) -> None:
    ids, total, _ = _list(module_client, **params)

    assert (ids, total) == (expected_ids, expected_total)


@pytest.mark.parametrize(
    "query",
    [
        "correlation_status=pending",
        "limit=0",
        "limit=5001",
        "offset=-1",
        "offset=9223372036854775808",
        "from=2026-01-01",
        "to=2026-13-01T00:00:00Z",
        "from=2026-01-02T00:00:00Z&to=2026-01-01T00:00:00Z",
    ],
)
def test_invalid_parameters(module_client: TestClient, query: str) -> None:
    response = module_client.get(f"/api/detections?{query}")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
