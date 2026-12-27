from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawMessage
from api.pipeline.runner import run_pipeline
from api.tests.factories import heartbeat, make_batch, message

CONFIG = load_pipeline_config()


def _beat(station_id: str, time: str, **overrides: Any) -> RawMessage:
    payload = heartbeat(station_id=station_id, timestamp=f"2026-01-01T{time}Z", **overrides)
    return message("heartbeat", payload, "2026-01-01T01:00:00.000Z")


def test_empty_database_has_no_stations(client: TestClient) -> None:
    response = client.get("/api/stations")

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "reference_time": None}


@pytest.fixture(scope="module")
def stations(
    module_database: Database,
    module_client: TestClient,
    tmp_path_factory: pytest.TempPathFactory,
) -> dict[str, Any]:
    messages = [
        _beat("ST-A", "00:00:00", status="offline", buffered_records=9),
        _beat("ST-A", "00:10:00", buffered_records=2),
        _beat("ST-B", "00:09:00", status="degraded", clock_offset_ms=1500),
        _beat("ST-C", "00:09:00", status="offline"),
        _beat("ST-D", "00:04:59"),
        _beat("ST-E", "00:05:00"),
        _beat("ST-F", "00:01:00", status="degraded"),
    ]
    run_pipeline(module_database, make_batch(tmp_path_factory.mktemp("s"), messages), CONFIG)
    return module_client.get("/api/stations").json()


def test_health_distinguishes_reported_status_and_staleness(stations: dict[str, Any]) -> None:
    assert stations["reference_time"] == "2026-01-01T00:10:00.000Z"
    assert stations["total"] == 6
    summary = [
        (s["station_id"], s["health"], s["reported_status"], s["is_stale"])
        for s in stations["items"]
    ]
    assert summary == [
        ("ST-A", "healthy", "online", False),
        ("ST-B", "degraded", "degraded", False),
        ("ST-C", "offline", "offline", False),
        ("ST-D", "offline", "online", True),
        # 恰好等於門檻不算逾時
        ("ST-E", "healthy", "online", False),
        ("ST-F", "offline", "degraded", True),
    ]


def test_item_describes_the_latest_heartbeat(stations: dict[str, Any]) -> None:
    first, second = stations["items"][:2]

    assert first["last_heartbeat_at"] == "2026-01-01T00:10:00.000Z"
    assert (first["buffered_records"], first["heartbeat_count"]) == (2, 2)
    assert second["last_heartbeat_at"] == "2026-01-01T00:08:58.500Z"
    assert (second["reported_clock_offset_ms"], second["heartbeat_count"]) == (1500, 1)
