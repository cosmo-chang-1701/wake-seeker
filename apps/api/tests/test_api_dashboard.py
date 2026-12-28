from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawMessage
from api.pipeline.runner import run_pipeline
from api.tests.factories import ais, heartbeat, make_batch, message, rf

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-02T06:10:05.000Z"
_NO_EVENTS = {"dark_target": 0, "ais_gap": 0, "implausible_jump": 0, "station_degraded": 0}


def _dark(event_id: str, timestamp: str) -> RawMessage:
    payload = rf(event_id=event_id, timestamp=timestamp, signal_strength_dbm=-70.0)
    return message("rf", payload, _RECEIVED)


def _first_batch() -> list[RawMessage]:
    return [
        # 趨勢區間為 01-01T06 至 01-02T05：前一筆落在區間外，其餘分別在首尾兩桶
        _dark("RF-OUT", "2026-01-01T05:59:59Z"),
        _dark("RF-FIRST", "2026-01-01T06:00:00Z"),
        _dark("RF-LAST", "2026-01-02T05:30:00Z"),
        message("ais", ais(timestamp="2026-01-01T01:00:00Z"), _RECEIVED),
        message("ais", ais(timestamp="bad"), _RECEIVED),
        message("heartbeat", heartbeat(timestamp="2026-01-02T05:00:00Z"), _RECEIVED),
        message(
            "heartbeat",
            heartbeat(station_id="ST-2", timestamp="2026-01-02T05:00:00Z", status="degraded"),
            _RECEIVED,
        ),
    ]


def _load(database: Database, tmp_path: Path, messages: list[RawMessage], name: str) -> None:
    run_pipeline(database, make_batch(tmp_path, messages, name), CONFIG)


def _summary(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/dashboard/summary")
    assert response.status_code == 200
    return response.json()


def test_empty_database_returns_zeros_and_nulls(client: TestClient) -> None:
    assert _summary(client) == {
        "synthetic": True,
        "data_time": None,
        "vessels_total": 0,
        "events_pending": 0,
        "stations": {"total": 0, "healthy": 0},
        "quality": {"score": None, "valid": 0, "quarantined": 0},
        "event_trend": [],
    }


def test_numbers_match_hand_computed_values_and_follow_the_data(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    _load(database, tmp_path, _first_batch(), "first.jsonl")

    body = _summary(client)

    assert body["data_time"] == "2026-01-02T05:30:00.000Z"
    assert (body["vessels_total"], body["events_pending"]) == (1, 3)
    assert body["stations"] == {"total": 2, "healthy": 1}
    assert body["quality"] == {"score": 6 / 7, "valid": 6, "quarantined": 1}
    trend = body["event_trend"]
    assert len(trend) == 24
    assert trend[0] == {
        "bucket_start": "2026-01-01T06:00:00.000Z",
        "counts": _NO_EVENTS | {"dark_target": 1},
    }
    assert trend[-1] == {
        "bucket_start": "2026-01-02T05:00:00.000Z",
        "counts": _NO_EVENTS | {"dark_target": 1},
    }
    assert [bucket["counts"] for bucket in trend[1:-1]] == [_NO_EVENTS] * 22

    second = [message("ais", ais(mmsi="999000002", timestamp="2026-01-02T06:10:00Z"), _RECEIVED)]
    _load(database, tmp_path, second, "second.jsonl")

    body = _summary(client)

    assert body["data_time"] == "2026-01-02T06:10:00.000Z"
    assert (body["vessels_total"], body["events_pending"]) == (2, 3)
    # 心跳逾時以最新心跳為基準，新的 AIS 資料不影響站點健康
    assert body["stations"] == {"total": 2, "healthy": 1}
    assert body["quality"] == {"score": 7 / 8, "valid": 7, "quarantined": 1}
    assert body["event_trend"][0]["bucket_start"] == "2026-01-01T07:00:00.000Z"
    assert sum(b["counts"]["dark_target"] for b in body["event_trend"]) == 1


def test_disposition_and_superseded_events_are_not_pending(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    _load(database, tmp_path, _first_batch(), "first.jsonl")
    ids = [
        row["event_id"]
        for row in database.fetch_all("SELECT event_id FROM events ORDER BY started_at_ms")
    ]

    database.execute("UPDATE events SET status = 'confirmed' WHERE event_id = ?", (ids[1],))

    body = _summary(client)
    assert body["events_pending"] == 2
    # 已處置的事件仍屬趨勢的一部分
    assert body["event_trend"][0]["counts"]["dark_target"] == 1

    database.execute("UPDATE events SET is_current = 0 WHERE event_id = ?", (ids[2],))

    body = _summary(client)
    assert body["events_pending"] == 1
    assert body["event_trend"][-1]["counts"] == _NO_EVENTS


def test_station_event_counts_as_pending_in_its_start_bucket(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    outage = [
        message(
            "heartbeat",
            heartbeat(timestamp=f"2026-01-02T03:{minute}:00Z", status="degraded"),
            _RECEIVED,
        )
        for minute in (58, 59)
    ]
    # 期間跨越整點，事件仍須歸入開始時間所在的桶
    outage.append(
        message(
            "heartbeat",
            heartbeat(timestamp="2026-01-02T04:00:00Z", status="degraded"),
            _RECEIVED,
        )
    )
    _load(database, tmp_path, [*_first_batch(), *outage], "station.jsonl")

    body = _summary(client)

    assert body["events_pending"] == 4
    counted = {
        bucket["bucket_start"]: bucket["counts"]["station_degraded"]
        for bucket in body["event_trend"]
        if bucket["counts"]["station_degraded"]
    }
    assert counted == {"2026-01-02T03:00:00.000Z": 1}
