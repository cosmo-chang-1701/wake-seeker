from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch, RawMessage
from api.pipeline.runner import run_pipeline
from api.tests.factories import ais, make_batch, message

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T00:00:05.000Z"
_MALFORMED = '{"mmsi": "999000001", 壞掉的內容\t'


def _messages() -> list[RawMessage]:
    return [
        message("ais", ais(mmsi="bad", lat=200.0), _RECEIVED),
        message("ais", _MALFORMED, _RECEIVED),
        message("ais", ais(), _RECEIVED),
    ]


def test_empty_database_returns_an_empty_list(client: TestClient) -> None:
    response = client.get("/api/quarantine")

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0}


@pytest.fixture(scope="module")
def batches(
    module_database: Database, tmp_path_factory: pytest.TempPathFactory
) -> tuple[RawBatch, RawBatch]:
    directory = tmp_path_factory.mktemp("q")
    first = make_batch(directory, _messages(), "first.jsonl")
    # 第二批重複第一批的壞內容，另加一筆自己的
    repeating = make_batch(
        directory,
        [_messages()[1], message("ais", ais(sog=-1.0), _RECEIVED)],
        "second.jsonl",
    )
    for batch in (first, repeating):
        run_pipeline(module_database, batch, CONFIG)
    return first, repeating


def test_lists_reasons_and_the_unchanged_payload(
    module_client: TestClient, batches: tuple[RawBatch, RawBatch]
) -> None:
    body = module_client.get("/api/quarantine").json()

    assert body["total"] == 3
    ids = [item["raw_id"] for item in body["items"]]
    assert ids == sorted(ids)
    items = {item["raw_id"]: item for item in body["items"]}
    two_reasons = items[f"{batches[0].batch_id}:000001"]
    assert two_reasons["reasons"] == [
        {"reason": "out_of_range", "field": "lat"},
        {"reason": "invalid_value", "field": "mmsi"},
    ]
    assert (two_reasons["source"], two_reasons["received_at"]) == ("ais", _RECEIVED)
    assert two_reasons["quarantined_at"].endswith("Z")
    malformed = items[f"{batches[0].batch_id}:000002"]
    assert malformed["raw_payload"] == _MALFORMED
    assert malformed["reasons"] == [{"reason": "malformed_payload", "field": ""}]


def test_batch_filter_follows_batch_content_and_pages(
    module_client: TestClient, batches: tuple[RawBatch, RawBatch]
) -> None:
    first, repeating = batches

    body = module_client.get("/api/quarantine", params={"batch_id": repeating.batch_id}).json()

    assert body["total"] == 2
    assert {item["raw_id"] for item in body["items"]} == {
        f"{first.batch_id}:000002",
        f"{repeating.batch_id}:000002",
    }
    page = module_client.get(
        "/api/quarantine", params={"batch_id": repeating.batch_id, "limit": 1, "offset": 1}
    ).json()
    assert page["total"] == 2
    assert page["items"] == body["items"][1:]
    unknown = module_client.get("/api/quarantine", params={"batch_id": "batch-" + "0" * 16})
    assert unknown.json() == {"items": [], "total": 0}


@pytest.mark.parametrize(
    "params",
    [
        {"batch_id": "batch-XYZ"},
        {"batch_id": "batch-" + "0" * 17},
        {"limit": 0},
        {"limit": 501},
        {"offset": -1},
        {"offset": 2**63},
    ],
)
def test_invalid_parameters_are_rejected(client: TestClient, params: dict[str, object]) -> None:
    response = client.get("/api/quarantine", params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
