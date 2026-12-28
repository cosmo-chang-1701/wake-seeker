"""ais_gap 的 RF 佐證界限：經資料庫跑完整管線，確認關聯結果確實傳到事件規則。"""

import json
from pathlib import Path
from typing import Any

import pytest

from api.db import Database
from api.dispositions import record_disposition
from api.pipeline import events as event_rules
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawMessage
from api.pipeline.runner import run_pipeline, run_single_stage
from api.schemas.events import DispositionRequest
from api.tests.factories import ais, make_batch, message, rf

CONFIG = load_pipeline_config()
# 晚於所有事件時間
_RECEIVED = "2026-01-01T06:00:00.000Z"
_GAP_VESSEL = "999000001"


def _ais(timestamp: str, **overrides: Any) -> RawMessage:
    return message("ais", ais(timestamp=timestamp, **overrides), _RECEIVED)


def _rf(event_id: str, timestamp: str, **overrides: Any) -> RawMessage:
    values = {
        "event_id": event_id,
        "timestamp": timestamp,
        "signal_strength_dbm": -70.0,
        "fingerprint_id": "FP-1",
    }
    return message("rf", rf(**(values | overrides)), _RECEIVED)


def _history() -> list[RawMessage]:
    """原地中斷 31 分鐘；兩端各一筆同指紋偵測，使指紋歷史指向該船。"""
    return [
        _ais("2026-01-01T00:00:00Z", sog=0.0),
        _ais("2026-01-01T00:31:00Z", sog=0.0),
        _rf("RF-BEFORE", "2026-01-01T00:00:00Z"),
        _rf("RF-AFTER", "2026-01-01T00:31:00Z"),
    ]


def _run(database: Database, tmp_path: Path, messages: list[RawMessage]) -> dict[str, Any]:
    """回傳現行事件，以類型為鍵。"""
    run_pipeline(database, make_batch(tmp_path, messages), CONFIG)
    rows = database.fetch_all("SELECT * FROM events WHERE is_current = 1")
    events = {row["event_type"]: row for row in rows}
    assert len(events) == len(rows)
    return events


def _observed(database: Database) -> dict[str, Any]:
    """中斷期間那筆偵測的現行關聯，用來確認測試前提成立。"""
    (row,) = database.fetch_all(
        "SELECT c.status, c.mmsi, c.fingerprint_mmsi FROM correlations c"
        " JOIN rf_detections d ON d.raw_id = c.anchor_raw_id"
        " WHERE c.kind = 'rf_ais' AND c.is_current = 1 AND d.detection_id = 'RF-MID'"
    )
    return row


def test_unreachable_fingerprint_detection_becomes_a_dark_target(
    database: Database, tmp_path: Path
) -> None:
    far = _rf("RF-MID", "2026-01-01T00:15:00Z", estimated_lat=11.5)

    events = _run(database, tmp_path, [*_history(), far])

    assert _observed(database) == {
        "status": "unmatched",
        "mmsi": None,
        "fingerprint_mmsi": _GAP_VESSEL,
    }
    assert set(events) == {"dark_target"}
    assert events["dark_target"]["lat"] == 11.5


def test_reachable_fingerprint_detection_supports_the_gap(
    database: Database, tmp_path: Path
) -> None:
    detour = _rf("RF-MID", "2026-01-01T00:15:00Z", estimated_lon=20.58)

    events = _run(database, tmp_path, [*_history(), detour])

    assert set(events) == {"ais_gap"}
    (evidence,) = json.loads(events["ais_gap"]["details_json"])["evidence"]
    assert (evidence["detection_id"], evidence["basis"]) == ("RF-MID", "fingerprint")


def test_detection_matched_to_another_vessel_is_not_evidence(
    database: Database, tmp_path: Path
) -> None:
    detection = _rf("RF-MID", "2026-01-01T00:15:00Z", estimated_lon=20.58)
    # 他船恰在偵測位置：指紋歷史仍指向中斷船舶，但本次關聯屬於他船
    other = _ais("2026-01-01T00:15:00Z", mmsi="999000002", lon=20.58, sog=0.0)

    events = _run(database, tmp_path, [*_history(), detection, other])

    assert _observed(database) == {
        "status": "matched",
        "mmsi": "999000002",
        "fingerprint_mmsi": _GAP_VESSEL,
    }
    assert events == {}


def test_detection_matched_to_the_gap_vessel_is_still_evidence(
    database: Database, tmp_path: Path
) -> None:
    # 中斷開始 60 秒後的偵測仍在關聯時間窗內，會關聯到中斷前的定位
    detection = _rf("RF-MID", "2026-01-01T00:01:00Z")

    events = _run(database, tmp_path, [*_history(), detection])

    assert _observed(database) == {
        "status": "matched",
        "mmsi": _GAP_VESSEL,
        "fingerprint_mmsi": _GAP_VESSEL,
    }
    assert set(events) == {"ais_gap"}
    (evidence,) = json.loads(events["ais_gap"]["details_json"])["evidence"]
    assert (evidence["detection_id"], evidence["basis"]) == ("RF-MID", "fingerprint")


def _snapshot(database: Database) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    return (
        database.fetch_all("SELECT * FROM events ORDER BY event_id"),
        database.fetch_all(
            "SELECT * FROM event_correlations ORDER BY event_id, correlation_id, role"
        ),
    )


def test_rerun_retires_a_disposed_gap_backed_by_an_unreachable_detection(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    far = _rf("RF-MID", "2026-01-01T00:15:00Z", estimated_lat=11.5)
    batch = make_batch(tmp_path, [*_history(), far])
    # 重現升級前的資料庫：當時指紋相符即成立，不檢查可達性
    with monkeypatch.context() as patch:
        patch.setattr(event_rules, "_reachable", lambda *args: True)
        run_pipeline(database, batch, CONFIG)
    (gap,), links = _snapshot(database)
    assert (gap["event_type"], gap["is_current"]) == ("ais_gap", 1)
    assert sorted(link["role"] for link in links) == ["evidence", "subject"]
    record_disposition(
        database,
        gap["event_id"],
        DispositionRequest(
            status="confirmed", expected_status="pending", operator_role="duty_operator"
        ),
    )

    run_single_stage(database, "serve", batch.batch_id, CONFIG)

    events, rerun_links = _snapshot(database)
    by_type = {event["event_type"]: event for event in events}
    assert set(by_type) == {"ais_gap", "dark_target"}
    assert (by_type["ais_gap"]["is_current"], by_type["ais_gap"]["status"]) == (0, "confirmed")
    assert by_type["dark_target"]["is_current"] == 1
    assert [link for link in rerun_links if link["event_id"] == gap["event_id"]] == links

    run_single_stage(database, "serve", batch.batch_id, CONFIG)

    assert _snapshot(database) == (events, rerun_links)
