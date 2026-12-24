import json
from pathlib import Path
from typing import Any

import pytest

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.landing import land_batch
from api.pipeline.messages import RawMessage
from api.pipeline.normalize import normalize_batch
from api.tests.factories import ais, heartbeat, make_batch, message, rf

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T00:00:05.000Z"


def _normalize(
    database: Database, tmp_path: Path, messages: list[RawMessage]
) -> list[dict[str, Any]]:
    batch = make_batch(tmp_path, messages)
    land_batch(database, batch)
    normalize_batch(database, batch.batch_id, CONFIG)
    return database.fetch_all("SELECT * FROM normalized_messages ORDER BY raw_id")


def test_timestamp_forms_give_one_instant(database: Database, tmp_path: Path) -> None:
    forms = [
        "2026-01-01T00:00:00Z",
        1767225600,
        1767225600000,
        "2026-01-01T08:00:00+08:00",
        "2026-01-01T00:00:00.000Z",
    ]
    rows = _normalize(
        database, tmp_path, [message("ais", ais(timestamp=t), _RECEIVED) for t in forms]
    )

    assert {row["event_time"] for row in rows} == {"2026-01-01T00:00:00.000Z"}
    assert {row["event_time_ms"] for row in rows} == {1767225600000}
    assert [row["format_normalized"] for row in rows] == [0, 1, 1, 1, 1]


def test_rounds_coordinates_and_unifies_names(database: Database, tmp_path: Path) -> None:
    rows = _normalize(
        database, tmp_path, [message("rf", rf(estimated_lat=10.123456789), _RECEIVED)]
    )

    fields = json.loads(rows[0]["fields_json"])
    assert (fields["detection_id"], fields["lat"], fields["lon"]) == ("RF-1", 10.12346, 20.5)
    assert "event_id" not in fields and "estimated_lat" not in fields
    assert rows[0]["format_normalized"] == 1


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        "[1]",
        '{"timestamp": NaN}',
        ais(timestamp="2026-01-01T00:00:00"),
        ais(timestamp=10**30, station_id="\u0000", ship_type="\ud800"),
        '{"lat": 1e999, "lon": -1e999}',
        heartbeat(clock_offset_ms=10**30),
    ],
)
def test_bad_content_never_raises(
    database: Database, tmp_path: Path, payload: dict[str, Any] | str
) -> None:
    source = "heartbeat" if isinstance(payload, dict) and "status" in payload else "ais"
    text = payload if isinstance(payload, str) else json.dumps(payload)

    assert len(_normalize(database, tmp_path, [message(source, text, _RECEIVED)])) == 1


def test_offset_starting_mid_batch(database: Database, tmp_path: Path) -> None:
    def at(minute: int, second: int = 0) -> str:
        return f"2026-01-01T00:{minute:02d}:{second:02d}Z"

    change = heartbeat(timestamp=at(10), clock_offset_ms=90000)
    rows = _normalize(
        database,
        tmp_path,
        [
            message("heartbeat", heartbeat(timestamp=at(0)), _RECEIVED),
            message("ais", ais(timestamp=at(5)), _RECEIVED),
            message("heartbeat", change, "2026-01-01T00:10:00.000Z"),
            message("heartbeat", change, "2026-01-01T00:10:01.000Z"),
            message("ais", ais(timestamp=at(10)), _RECEIVED),
            message("rf", rf(timestamp=at(12)), _RECEIVED),
            message("ais", ais(timestamp=at(12), station_id="ST-2"), _RECEIVED),
        ],
    )

    first, changed = rows[0]["raw_id"], rows[2]["raw_id"]
    assert [(row["clock_offset_ms"], row["clock_heartbeat_raw_id"]) for row in rows] == [
        (0, first),
        (0, first),
        (90000, changed),
        (90000, changed),
        (90000, changed),
        (90000, changed),
        (0, None),
    ]
    assert rows[4]["event_time"] == "2026-01-01T00:08:30.000Z"
    assert rows[4]["reported_time"] == "2026-01-01T00:10:00.000Z"


def test_duplicated_heartbeat_is_stable_across_reruns(database: Database, tmp_path: Path) -> None:
    beat = heartbeat(clock_offset_ms=90000)
    messages = [
        message("heartbeat", beat, "2026-01-01T00:00:03.000Z"),
        message("heartbeat", beat, "2026-01-01T00:00:02.000Z"),
        message("ais", ais(timestamp="2026-01-01T00:01:00Z"), _RECEIVED),
    ]
    rows = _normalize(database, tmp_path, messages)
    batch_id = rows[0]["batch_id"]
    normalize_batch(database, batch_id, CONFIG)

    assert database.fetch_all("SELECT * FROM normalized_messages ORDER BY raw_id") == rows
    assert len(rows) == 3
    # 三筆都指向最早收到的那一筆心跳
    assert {row["clock_heartbeat_raw_id"] for row in rows} == {rows[1]["raw_id"]}


@pytest.mark.parametrize(("delay_s", "late"), [(610, 1), (600, 1), (590, 0)])
def test_lateness_uses_corrected_time(
    database: Database, tmp_path: Path, delay_s: int, late: int
) -> None:
    # 真實時間 00:00:00；站台時鐘快 90 秒
    received = f"2026-01-01T00:{delay_s // 60:02d}:{delay_s % 60:02d}.000Z"
    rows = _normalize(
        database,
        tmp_path,
        [
            message("heartbeat", heartbeat(clock_offset_ms=90000), _RECEIVED),
            message("ais", ais(timestamp="2026-01-01T00:01:30Z"), received),
        ],
    )

    assert rows[1]["arrival_lag_ms"] == delay_s * 1000
    assert rows[1]["late_arrival"] == late
