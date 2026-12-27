from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch
from api.pipeline.runner import run_landing, run_pipeline, run_single_stage
from api.routes.vessels import breaks_segment
from api.tests.factories import ais, make_batch, message

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T02:00:00.000Z"
_ANOMALOUS = "999000001"
_UNENRICHED = "999000002"
_INTERLEAVED = "999000003"


def _batch(directory: Path, mmsi: str, fixes: list[tuple[str, float]], name: str) -> RawBatch:
    return make_batch(
        directory,
        [
            message("ais", ais(mmsi=mmsi, timestamp=f"2026-01-01T{clock}Z", lat=lat), _RECEIVED)
            for clock, lat in fixes
        ],
        name,
    )


@pytest.fixture(scope="module")
def batches(
    module_database: Database, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, RawBatch]:
    directory = tmp_path_factory.mktemp("batches")
    anomalous = _batch(
        directory,
        _ANOMALOUS,
        [
            ("00:00:00", 10.50),
            ("00:10:00", 10.51),
            ("00:50:00", 10.52),  # 中斷
            ("01:00:00", 10.53),
            ("01:10:00", 11.53),  # 跳變
            ("01:20:00", 10.55),  # 返回
            ("01:30:00", 10.56),
        ],
        "anomalous.jsonl",
    )
    first = _batch(
        directory,
        _INTERLEAVED,
        [("00:00:00", 10.50), ("00:05:00", 10.505), ("00:20:00", 10.52)],
        "first.jsonl",
    )
    second = _batch(
        directory,
        _INTERLEAVED,
        [("00:10:00", 10.51), ("00:15:00", 10.515)],
        "second.jsonl",
    )
    for batch in (anomalous, first, second):
        run_pipeline(module_database, batch, CONFIG)
    # 只做到驗證去重：定位已存在，但沒有衍生特徵
    unenriched = _batch(
        directory, _UNENRICHED, [("00:00:00", 10.50), ("00:10:00", 10.51)], "unenriched.jsonl"
    )
    run_landing(module_database, unenriched)
    run_single_stage(module_database, "normalize", unenriched.batch_id, CONFIG)
    run_single_stage(module_database, "dedupe_validate", unenriched.batch_id, CONFIG)
    return {"anomalous": anomalous, "first": first, "second": second}


def _points(client: TestClient, mmsi: str, **params: str) -> list[dict[str, Any]]:
    response = client.get(f"/api/vessels/{mmsi}/track", params=params)
    assert response.status_code == 200
    body = response.json()
    assert body["mmsi"] == mmsi
    return body["points"]


@pytest.mark.parametrize(
    ("enriched_raw_id", "prev_raw_id", "stored", "previous", "expected"),
    [
        ("b", "a", 0, "a", False),
        ("b", "a", 1, "a", True),
        ("b", "x", 0, "a", True),
        ("b", None, 0, "a", True),
        ("b", "a", 0, None, True),
        (None, None, None, "a", True),
    ],
)
def test_breaks_segment(
    enriched_raw_id: str | None,
    prev_raw_id: str | None,
    stored: int | None,
    previous: str | None,
    expected: bool,
) -> None:
    row = {
        "enriched_raw_id": enriched_raw_id,
        "prev_raw_id": prev_raw_id,
        "segment_break": stored,
    }

    assert breaks_segment(row, previous) is expected


def test_vessels_are_listed_by_mmsi(
    module_client: TestClient, batches: dict[str, RawBatch]
) -> None:
    body = module_client.get("/api/vessels").json()

    # 未執行 serve 的船舶不在清單中
    assert body["total"] == 2
    assert [item["mmsi"] for item in body["items"]] == [_ANOMALOUS, _INTERLEAVED]
    assert body["items"][0] == {
        "mmsi": _ANOMALOUS,
        "ship_type": "cargo",
        "last_raw_id": f"{batches['anomalous'].batch_id}:000007",
        "batch_id": batches["anomalous"].batch_id,
        "last_event_time": "2026-01-01T01:30:00.000Z",
        "lat": 10.56,
        "lon": 20.5,
        "sog": 12.0,
        "cog": 90.0,
    }


def test_track_breaks_at_gap_and_jump(
    module_client: TestClient, batches: dict[str, RawBatch]
) -> None:
    points = _points(module_client, _ANOMALOUS)

    assert [p["segment_break"] for p in points] == [True, False, True, False, True, True, False]
    assert [p["is_gap"] for p in points] == [False, False, True, False, False, False, False]
    assert [p["is_jump"] for p in points] == [False, False, False, False, True, False, False]
    assert points[0] == {
        "raw_id": f"{batches['anomalous'].batch_id}:000001",
        "event_time": "2026-01-01T00:00:00.000Z",
        "lat": 10.5,
        "lon": 20.5,
        "sog": 12.0,
        "cog": 90.0,
        "station_id": "ST-1",
        "late_arrival": points[0]["late_arrival"],
        "clock_offset_ms": 0,
        "is_gap": False,
        "is_jump": False,
        "segment_break": True,
    }
    assert isinstance(points[0]["late_arrival"], bool)


def test_track_without_enrichment_breaks_everywhere(
    module_client: TestClient, batches: dict[str, RawBatch]
) -> None:
    points = _points(module_client, _UNENRICHED)

    assert [(p["segment_break"], p["is_gap"], p["is_jump"]) for p in points] == [
        (True, None, None)
    ] * 2


def test_interleaved_batches_are_never_connected(
    module_client: TestClient, batches: dict[str, RawBatch]
) -> None:
    points = _points(module_client, _INTERLEAVED)

    owners = [p["raw_id"].split(":")[0] for p in points]
    first, second = batches["first"].batch_id, batches["second"].batch_id
    assert owners == [first, first, second, second, first]
    assert [p["segment_break"] for p in points] == [True, False, True, False, True]


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-01-01T00:10:00Z", "2026-01-01T01:00:00Z"),
        ("2026-01-01T08:10:00+08:00", "2026-01-01T09:00:00+08:00"),
    ],
)
def test_track_range_is_inclusive(
    module_client: TestClient, batches: dict[str, RawBatch], start: str, end: str
) -> None:
    points = _points(module_client, _ANOMALOUS, **{"from": start, "to": end})

    assert [p["event_time"][11:16] for p in points] == ["00:10", "00:50", "01:00"]
    # 裁切後的首點不與範圍外的前一點相連
    assert [p["segment_break"] for p in points] == [True, True, False]


def test_track_with_empty_range_returns_no_points(
    module_client: TestClient, batches: dict[str, RawBatch]
) -> None:
    assert _points(module_client, _ANOMALOUS, **{"from": "2027-01-01T00:00:00Z"}) == []


@pytest.mark.parametrize(
    ("path", "status_code", "code"),
    [
        ("/api/vessels/999999999/track", 404, "vessel_not_found"),
        ("/api/vessels/12345678/track", 422, "invalid_request"),
        ("/api/vessels/99900000a/track", 422, "invalid_request"),
        (f"/api/vessels/{_ANOMALOUS}/track?from=yesterday", 422, "invalid_request"),
        (f"/api/vessels/{_ANOMALOUS}/track?to=2026-01-01T00:00:00", 422, "invalid_request"),
        (
            f"/api/vessels/{_ANOMALOUS}/track?from=2026-01-02T00:00:00Z&to=2026-01-01T00:00:00Z",
            422,
            "invalid_request",
        ),
    ],
)
def test_track_errors(
    module_client: TestClient,
    batches: dict[str, RawBatch],
    path: str,
    status_code: int,
    code: str,
) -> None:
    response = module_client.get(path)

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
