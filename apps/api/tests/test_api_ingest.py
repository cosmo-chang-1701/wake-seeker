import hashlib
import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.db import Database
from api.dependencies import get_service_config
from api.pipeline.runner import _PIPELINE_LOCK
from api.service_config import DashboardConfig, IngestConfig, ServiceConfig, StationsConfig
from api.tests.factories import ais, table_counts

_URL = "/api/ingest/batch"
_NDJSON = {"Content-Type": "application/x-ndjson"}
_CONTENT = (
    json.dumps(
        {
            "source": "ais",
            "received_at": "2026-01-01T00:00:05.000Z",
            "payload": json.dumps(ais()),
        }
    )
    + "\n"
).encode("utf-8")


def _raw_rows(database: Database) -> list[dict[str, Any]]:
    return database.fetch_all("SELECT * FROM raw_messages ORDER BY raw_id")


def test_same_bytes_twice_are_idempotent(client: TestClient, database: Database) -> None:
    first = client.post(_URL, content=_CONTENT, headers=_NDJSON)
    rows = _raw_rows(database)
    second = client.post(_URL, content=_CONTENT, headers=_NDJSON)

    assert first.status_code == second.status_code == 200
    digest = hashlib.sha256(_CONTENT).hexdigest()
    assert first.json() == {
        "batch_id": f"batch-{digest[:16]}",
        "content_sha256": digest,
        "message_count": 1,
        "new_count": 1,
        "run_id": first.json()["run_id"],
    }
    assert second.json()["batch_id"] == first.json()["batch_id"]
    assert second.json()["new_count"] == 0
    assert _raw_rows(database) == rows
    stored = database.fetch_all("SELECT source_name FROM ingest_batches")
    assert stored == [{"source_name": "api-upload"}]


@pytest.mark.parametrize(
    ("query", "content", "content_type", "status_code", "code"),
    [
        ("", _CONTENT, "application/json", 415, "unsupported_media_type"),
        ("", _CONTENT, "text/plain", 415, "unsupported_media_type"),
        ("", b"", "application/x-ndjson", 422, "invalid_batch"),
        ("", b"not json\n", "application/x-ndjson", 422, "invalid_batch"),
        ("", b"\xff\n", "application/x-ndjson", 422, "invalid_batch"),
        ("?source_name=a%00b", _CONTENT, "application/x-ndjson", 422, "invalid_request"),
        # 落單 surrogate 的 UTF-8 形式
        ("?source_name=%ED%A0%80", _CONTENT, "application/x-ndjson", 422, "invalid_request"),
        ("?source_name=%FF", _CONTENT, "application/x-ndjson", 422, "invalid_request"),
        (f"?source_name={'a' * 201}", _CONTENT, "application/x-ndjson", 422, "invalid_request"),
    ],
)
def test_rejected_uploads_write_nothing(
    client: TestClient,
    database: Database,
    query: str,
    content: bytes,
    content_type: str,
    status_code: int,
    code: str,
) -> None:
    response = client.post(_URL + query, content=content, headers={"Content-Type": content_type})

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
    assert set(table_counts(database).values()) == {0}


def test_longest_source_name_is_accepted(client: TestClient, database: Database) -> None:
    name = "船" * 200

    response = client.post(_URL, params={"source_name": name}, content=_CONTENT, headers=_NDJSON)

    assert response.status_code == 200
    assert database.fetch_all("SELECT source_name FROM ingest_batches") == [{"source_name": name}]


@pytest.mark.parametrize(("extra", "status_code"), [(0, 200), (-1, 413)])
def test_upload_size_limit(client: TestClient, extra: int, status_code: int) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    app.dependency_overrides[get_service_config] = lambda: ServiceConfig(
        ingest=IngestConfig(max_upload_bytes=len(_CONTENT) + extra),
        stations=StationsConfig(heartbeat_stale_after_s=300),
        dashboard=DashboardConfig(trend_window_h=24),
    )

    response = client.post(_URL, content=_CONTENT, headers=_NDJSON)

    assert response.status_code == status_code
    if status_code == 413:
        assert response.json()["error"]["code"] == "payload_too_large"


def test_busy_pipeline_is_reported(client: TestClient, database: Database) -> None:
    with database.exclusive(_PIPELINE_LOCK) as acquired:
        assert acquired
        response = client.post(_URL, content=_CONTENT, headers=_NDJSON)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "pipeline_busy"
