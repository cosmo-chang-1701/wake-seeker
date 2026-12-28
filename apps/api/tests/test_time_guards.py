"""時間防護：壞心跳不得校時、荒謬偏移與未來時間的訊息一律隔離。"""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.config import DEFAULT_CONFIG_PATH, load_pipeline_config
from api.pipeline.messages import RawBatch, RawMessage
from api.pipeline.quality import measure_batch
from api.pipeline.runner import run_pipeline, run_single_stage
from api.tests.factories import ais, heartbeat, make_batch, message, rf

CONFIG = load_pipeline_config()
_LIMIT_MS = 3_600_000
# 晚於本模組多數事件時間的接收時間
_AFTERWARDS = "2026-01-01T03:00:00.000Z"
_STAGE_TABLES = {
    "normalized_messages": "raw_id",
    "deduped_messages": "raw_id",
    "ais_positions": "raw_id",
    "rf_detections": "raw_id",
    "station_heartbeats": "raw_id",
    "quarantine": "raw_id",
    "quarantine_reasons": "raw_id, reason, field",
}


def _at(clock: str) -> str:
    return f"2026-01-01T{clock}Z"


def _received(clock: str) -> str:
    return f"2026-01-01T{clock}.000Z"


def _run(
    database: Database, tmp_path: Path, messages: list[RawMessage], name: str = "batch.jsonl"
) -> RawBatch:
    batch = make_batch(tmp_path, messages, name)
    run_pipeline(database, batch, CONFIG)
    return batch


def _normalized(database: Database, batch: RawBatch) -> list[dict[str, Any]]:
    """依批次內順序回傳正規化結果。"""
    return database.fetch_all(
        "SELECT * FROM normalized_messages WHERE batch_id = ? ORDER BY raw_id", (batch.batch_id,)
    )


def _reasons(database: Database, raw_id: str) -> list[tuple[str, str]]:
    rows = database.fetch_all(
        "SELECT reason, field FROM quarantine_reasons WHERE raw_id = ? ORDER BY reason, field",
        (raw_id,),
    )
    return [(row["reason"], row["field"]) for row in rows]


def _corrections(rows: list[dict[str, Any]]) -> list[tuple[int, str | None]]:
    return [(row["clock_offset_ms"], row["clock_heartbeat_raw_id"]) for row in rows]


_FUTURE = ("future_timestamp", "timestamp")


def _stage_rows(database: Database) -> dict[str, list[dict[str, Any]]]:
    return {
        table: database.fetch_all(f"SELECT * FROM {table} ORDER BY {order}")
        for table, order in _STAGE_TABLES.items()
    }


def _config_with(directory: Path, key: str, configured: str, value: str) -> Path:
    """複製預設設定檔，僅改寫一個鍵的值。"""
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    line = f"\n{key} = {configured}\n"
    assert line in text
    path = directory / "pipeline.toml"
    path.write_text(text.replace(line, f"\n{key} = {value}\n"), encoding="utf-8")
    return path


def test_thresholds_come_from_config() -> None:
    assert (CONFIG.clock_offset_max_ms, CONFIG.future_tolerance_s) == (_LIMIT_MS, 120)


@pytest.mark.parametrize(
    ("key", "configured"),
    [("clock_offset_max_ms", "3_600_000"), ("future_tolerance_s", "120")],
)
@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "1.5", "true"])
def test_thresholds_that_are_not_positive_integers_fail_at_load(
    tmp_path: Path, key: str, configured: str, value: str
) -> None:
    path = _config_with(tmp_path, key, configured, value)

    with pytest.raises(ValueError, match=key):
        load_pipeline_config(path)


def test_offset_limit_is_capped_at_the_bigint_maximum(tmp_path: Path) -> None:
    def load(value: int) -> int:
        path = _config_with(tmp_path, "clock_offset_max_ms", "3_600_000", str(value))
        return load_pipeline_config(path).clock_offset_max_ms

    assert load(2**63 - 1) == 2**63 - 1
    with pytest.raises(ValueError, match="clock_offset_max_ms"):
        load(2**63)


def test_invalid_heartbeat_never_becomes_a_clock_source(
    database: Database, tmp_path: Path
) -> None:
    batch = _run(
        database,
        tmp_path,
        [
            message("heartbeat", heartbeat(clock_offset_ms=30_000), _AFTERWARDS),
            message(
                "heartbeat",
                heartbeat(timestamp=_at("00:05:00"), status="asleep", clock_offset_ms=90_000),
                _AFTERWARDS,
            ),
            message("ais", ais(timestamp=_at("00:10:00")), _AFTERWARDS),
            message("rf", rf(timestamp=_at("00:11:00")), _AFTERWARDS),
        ],
    )

    rows = _normalized(database, batch)
    earlier, asleep = rows[0]["raw_id"], rows[1]["raw_id"]
    # 壞心跳自身也改用較早的有效心跳
    assert _corrections(rows) == [(30_000, earlier)] * 4
    assert rows[2]["event_time"] == "2026-01-01T00:09:30.000Z"
    assert _reasons(database, asleep) == [("invalid_value", "status")]


@pytest.mark.parametrize("offset", [_LIMIT_MS, -_LIMIT_MS, _LIMIT_MS + 1, -_LIMIT_MS - 1])
def test_clock_offset_limit(database: Database, tmp_path: Path, offset: int) -> None:
    accepted = abs(offset) == _LIMIT_MS
    batch = _run(
        database,
        tmp_path,
        [
            message(
                "heartbeat",
                heartbeat(timestamp=_at("01:00:00"), clock_offset_ms=offset),
                _received("03:00:00"),
            ),
            message("ais", ais(timestamp=_at("01:01:00")), _received("03:00:00")),
        ],
    )

    rows = _normalized(database, batch)
    beat = rows[0]["raw_id"]
    expected = (offset, beat) if accepted else (0, None)
    assert _corrections(rows) == [expected, expected]
    assert rows[1]["event_time_ms"] - rows[0]["event_time_ms"] == 60_000
    assert _reasons(database, beat) == ([] if accepted else [("out_of_range", "clock_offset_ms")])


@pytest.mark.parametrize("offset", [-(2**63) - 1, -(10**30)])
def test_absurd_offset_is_only_out_of_range(
    database: Database, tmp_path: Path, offset: int
) -> None:
    batch = _run(
        database,
        tmp_path,
        [
            message("heartbeat", heartbeat(clock_offset_ms=offset), _received("00:00:05")),
            message("ais", ais(timestamp=_at("00:01:00")), _received("00:01:05")),
        ],
    )

    rows = _normalized(database, batch)
    assert _corrections(rows) == [(0, None)] * 2
    assert rows[1]["event_time"] == "2026-01-01T00:01:00.000Z"
    assert _reasons(database, rows[0]["raw_id"]) == [("out_of_range", "clock_offset_ms")]
    assert len(database.fetch_all("SELECT raw_id FROM ais_positions")) == 1


@pytest.mark.parametrize(
    ("source", "payload_factory", "table"),
    [
        ("ais", ais, "ais_positions"),
        ("rf", rf, "rf_detections"),
        ("heartbeat", heartbeat, "station_heartbeats"),
    ],
)
@pytest.mark.parametrize(
    ("clock", "accepted"), [("00:02:00.000", True), ("00:02:00.001", False)]
)
def test_future_tolerance_boundary(
    database: Database,
    tmp_path: Path,
    source: str,
    payload_factory: Any,
    table: str,
    clock: str,
    accepted: bool,
) -> None:
    payload = payload_factory(timestamp=_at(clock))
    batch = _run(database, tmp_path, [message(source, payload, _received("00:00:00"))])

    raw_id = f"{batch.batch_id}:000001"
    assert _reasons(database, raw_id) == ([] if accepted else [_FUTURE])
    assert len(database.fetch_all(f"SELECT raw_id FROM {table}")) == int(accepted)


def test_future_reason_is_recorded_with_other_reasons(
    database: Database, tmp_path: Path
) -> None:
    payload = ais(timestamp="2099-01-01T00:00:00Z", sog=-1.0)
    batch = _run(database, tmp_path, [message("ais", payload, _AFTERWARDS)])

    assert _reasons(database, f"{batch.batch_id}:000001") == [_FUTURE, ("out_of_range", "sog")]


def test_future_heartbeat_is_untrusted_through_every_copy(
    database: Database, tmp_path: Path
) -> None:
    beat = heartbeat(timestamp=_at("00:10:00"), clock_offset_ms=30_000)
    batch = _run(
        database,
        tmp_path,
        [
            # 較晚收到的複本排在前面：決定結論的是接收時間而非行號
            message("heartbeat", beat, _received("00:10:31")),
            message("heartbeat", beat, _received("00:00:00")),
            message("ais", ais(timestamp=_at("00:11:00")), _AFTERWARDS),
        ],
    )

    rows = _normalized(database, batch)
    assert _corrections(rows) == [(0, None)] * 3
    assert _reasons(database, rows[1]["raw_id"]) == [_FUTURE]
    assert database.fetch_all("SELECT raw_id FROM station_heartbeats") == []


_SHARED_BEAT = heartbeat(timestamp=_at("00:10:00"), clock_offset_ms=30_000)
# 同一內容的兩次收件：較早者超出未來容許值，較晚者合格
_SHARED_RECEIPTS = {"future": _received("00:00:00"), "valid": _received("00:10:31")}
_SHARED_MMSI = {"future": "999000001", "valid": "999000002"}


def _sharing_batch(tmp_path: Path, receipt: str) -> RawBatch:
    """含共用心跳與一筆 AIS 的批次；receipt 決定心跳的收件時間。"""
    return make_batch(
        tmp_path,
        [
            message("heartbeat", _SHARED_BEAT, _SHARED_RECEIPTS[receipt]),
            # 兩批次的 AIS 內容須相異，否則後者只是重複
            message(
                "ais",
                ais(mmsi=_SHARED_MMSI[receipt], timestamp=_at("00:11:00")),
                _AFTERWARDS,
            ),
        ],
        f"{receipt}.jsonl",
    )


def test_heartbeat_quarantined_by_an_earlier_batch_corrects_nothing(
    database: Database, tmp_path: Path
) -> None:
    run_pipeline(database, _sharing_batch(tmp_path, "future"), CONFIG)
    later = _sharing_batch(tmp_path, "valid")
    run_pipeline(database, later, CONFIG)

    # 此複本單獨看並不在未來，但保留筆的收件在未來
    assert _corrections(_normalized(database, later)) == [(0, None)] * 2
    heartbeats = measure_batch(database, later.batch_id).to_report()["sources"]["heartbeat"]
    assert (heartbeats["valid"], heartbeats["quarantined"]) == (0, 1)


def test_valid_owner_is_trusted_by_a_batch_with_an_earlier_receipt(
    database: Database, tmp_path: Path
) -> None:
    owner = _sharing_batch(tmp_path, "valid")
    run_pipeline(database, owner, CONFIG)
    other = _sharing_batch(tmp_path, "future")
    run_pipeline(database, other, CONFIG)

    # 去重依保留筆判定為有效，正規化須得出相同結論
    owner_beat = f"{owner.batch_id}:000001"
    assert _corrections(_normalized(database, other))[1] == (30_000, f"{other.batch_id}:000001")
    heartbeats = measure_batch(database, other.batch_id).to_report()["sources"]["heartbeat"]
    assert (heartbeats["valid"], heartbeats["quarantined"]) == (1, 0)
    assert database.fetch_all("SELECT raw_id FROM station_heartbeats") == [{"raw_id": owner_beat}]


def test_stale_valid_status_of_the_owner_is_ignored(
    database: Database, tmp_path: Path
) -> None:
    lenient = replace(CONFIG, future_tolerance_s=3600)
    run_pipeline(database, _sharing_batch(tmp_path, "future"), lenient)
    assert database.fetch_all(
        "SELECT validation_status FROM deduped_messages WHERE source = 'heartbeat'"
    ) == [{"validation_status": "valid"}]

    later = _sharing_batch(tmp_path, "valid")
    run_pipeline(database, later, CONFIG)

    assert _corrections(_normalized(database, later)) == [(0, None)] * 2


@pytest.mark.parametrize("rerun_order", [(0, 1), (1, 0)], ids=["owner_first", "owner_last"])
@pytest.mark.parametrize(
    ("load_order", "offset"),
    # 保留筆屬於先載入的批次，兩批次的 AIS 一律依其收件判定
    [(("future", "valid"), 0), (("valid", "future"), 30_000)],
    ids=["quarantined_owner", "valid_owner"],
)
def test_cross_batch_reruns_give_identical_rows(
    database: Database,
    tmp_path: Path,
    load_order: tuple[str, str],
    offset: int,
    rerun_order: tuple[int, int],
) -> None:
    batches = [_sharing_batch(tmp_path, receipt) for receipt in load_order]
    for batch in batches:
        run_pipeline(database, batch, CONFIG)
    first = _stage_rows(database)
    corrected = database.fetch_all(
        "SELECT clock_offset_ms FROM normalized_messages WHERE source = 'ais'"
    )
    assert [row["clock_offset_ms"] for row in corrected] == [offset] * 2

    for index in rerun_order:
        for stage in ("normalize", "dedupe_validate"):
            run_single_stage(database, stage, batches[index].batch_id, CONFIG)

    assert _stage_rows(database) == first


def test_heartbeat_future_by_its_own_offset_is_never_shown(
    database: Database, tmp_path: Path
) -> None:
    batch = _run(
        database,
        tmp_path,
        [
            message("heartbeat", heartbeat(clock_offset_ms=15_000), _received("00:00:05")),
            message(
                "heartbeat",
                heartbeat(timestamp=_at("00:01:00"), clock_offset_ms=-600_000),
                _received("00:01:00"),
            ),
            message("ais", ais(timestamp=_at("00:02:00")), _received("00:02:00")),
        ],
    )

    rows = _normalized(database, batch)
    earlier, bad = rows[0]["raw_id"], rows[1]["raw_id"]
    assert _corrections(rows) == [(15_000, earlier)] * 3
    assert _reasons(database, bad) == [_FUTURE]
    shown = database.fetch_all(
        "SELECT raw_id, reported_clock_offset_ms FROM station_heartbeats"
    )
    assert shown == [{"raw_id": earlier, "reported_clock_offset_ms": 15_000}]


def _fast_ais(true_clock: str, reported_clock: str) -> RawMessage:
    """時鐘快 10 分鐘的站台所送出的 AIS。"""
    return message("ais", ais(timestamp=_at(reported_clock)), _received(true_clock))


def _fast_beat(true_clock: str, reported_clock: str, **overrides: Any) -> RawMessage:
    payload = heartbeat(timestamp=_at(reported_clock), clock_offset_ms=600_000, **overrides)
    return message("heartbeat", payload, _received(true_clock))


@pytest.mark.parametrize(
    "heartbeats",
    [
        pytest.param([], id="no_heartbeats"),
        pytest.param(
            [_fast_beat("00:00:00", "00:10:00", status="asleep")], id="all_heartbeats_rejected"
        ),
        pytest.param([_fast_beat("00:02:00", "00:12:00")], id="batch_start"),
    ],
)
def test_fast_station_is_quarantined_until_a_valid_heartbeat(
    database: Database, tmp_path: Path, heartbeats: list[RawMessage]
) -> None:
    batch = _run(database, tmp_path, [_fast_ais("00:01:00", "00:11:00"), *heartbeats])

    assert _reasons(database, f"{batch.batch_id}:000001") == [_FUTURE]
    assert database.fetch_all("SELECT raw_id FROM ais_positions") == []


def test_fast_station_is_corrected_after_a_valid_heartbeat(
    database: Database, tmp_path: Path
) -> None:
    batch = _run(
        database,
        tmp_path,
        [_fast_beat("00:00:00", "00:10:00"), _fast_ais("00:01:00", "00:11:00")],
    )

    positions = database.fetch_all("SELECT raw_id, event_time FROM ais_positions")
    assert positions == [
        {"raw_id": f"{batch.batch_id}:000002", "event_time": "2026-01-01T00:01:00.000Z"}
    ]


def test_one_future_heartbeat_does_not_distort_health_or_trend(
    database: Database, client: TestClient, tmp_path: Path
) -> None:
    received = _received("00:05:00")
    _run(
        database,
        tmp_path,
        [
            message("heartbeat", heartbeat(station_id="ST-1"), received),
            message("heartbeat", heartbeat(station_id="ST-2"), received),
            message("rf", rf(signal_strength_dbm=-70.0), received),
        ],
        "a.jsonl",
    )
    stations = client.get("/api/stations").json()
    summary = client.get("/api/dashboard/summary").json()
    assert [item["health"] for item in stations["items"]] == ["healthy", "healthy"]
    assert sum(sum(bucket["counts"].values()) for bucket in summary["event_trend"]) == 1

    future = heartbeat(station_id="ST-3", timestamp="2099-01-01T00:00:00Z")
    _run(database, tmp_path, [message("heartbeat", future, received)], "b.jsonl")

    assert client.get("/api/stations").json() == stations
    after = client.get("/api/dashboard/summary").json()
    for name in ("data_time", "stations", "event_trend"):
        assert after[name] == summary[name]


def _mixed_messages() -> list[RawMessage]:
    future_beat = heartbeat(timestamp=_at("04:00:00"), clock_offset_ms=30_000)
    return [
        message("heartbeat", heartbeat(clock_offset_ms=30_000), _AFTERWARDS),
        message("heartbeat", future_beat, _AFTERWARDS),
        message("heartbeat", future_beat, _received("05:00:00")),
        message("ais", ais(timestamp=_at("00:10:00")), _AFTERWARDS),
        message("ais", ais(timestamp=_at("04:00:00")), _AFTERWARDS),
        message("ais", ais(timestamp=_at("04:00:00")), _AFTERWARDS),
        message("rf", rf(), _AFTERWARDS),
        message("rf", rf(event_id="RF-2", timestamp=_at("04:00:00")), _AFTERWARDS),
    ]


def test_reruns_give_identical_rows(database: Database, tmp_path: Path) -> None:
    batch = _run(database, tmp_path, _mixed_messages())
    first = _stage_rows(database)
    assert len(first["quarantine"]) == 3
    for stage in ("normalize", "dedupe_validate"):
        run_single_stage(database, stage, batch.batch_id, CONFIG)

    assert _stage_rows(database) == first


def test_future_messages_keep_the_counts_balanced(database: Database, tmp_path: Path) -> None:
    batch = _run(database, tmp_path, _mixed_messages())

    report = measure_batch(database, batch.batch_id).to_report()

    assert {
        source: (
            entry["received"],
            entry["duplicate"],
            entry["valid"],
            entry["quarantined"],
            entry["balanced"],
        )
        for source, entry in report["sources"].items()
    } == {
        "ais": (3, 1, 1, 1, True),
        "rf": (2, 0, 1, 1, True),
        "heartbeat": (3, 1, 1, 1, True),
    }
