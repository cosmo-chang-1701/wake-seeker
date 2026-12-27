import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from api import db
from api.db import Database, apply_migrations

_PREVIOUS_VERSION = "0006_event_dispositions_append_only"
_VERSION = "0007_station_events"
_TIME = "2026-01-01T00:00:00.000Z"
_ENDED_TIME = "2026-01-01T00:05:00.000Z"
_DETECTED_TIME = "2026-01-01T00:09:00.000Z"
_PRESERVED = {
    "events": "event_id",
    "correlations": "correlation_id",
    "event_correlations": "event_id, correlation_id",
    "event_dispositions": "disposition_id",
}

Rows = dict[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class Upgraded:
    database: Database
    applied: list[str]
    before: Rows


def _copy_migrations(source: Path, target: Path, last: str) -> Path:
    """只複製版本不晚於 last 的 migration，之後新增的版本不影響本測試。"""
    target.mkdir()
    for path in source.glob("*.sql"):
        if path.name.split(".")[0] <= last:
            shutil.copy(path, target / path.name)
    return target


@pytest.fixture
def upgrade_migrations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """讓之後建立的資料庫停在本次 migration 之前的版本，回傳升級用目錄。"""
    original = db.MIGRATIONS_DIR
    old = _copy_migrations(original, tmp_path / "old_migrations", _PREVIOUS_VERSION)
    monkeypatch.setattr(db, "MIGRATIONS_DIR", old)
    return _copy_migrations(original, tmp_path / "upgrade_migrations", _VERSION)


# upgrade_migrations 必須排在 database 之前，資料庫才會以舊版結構建立
@pytest.fixture
def upgraded(
    upgrade_migrations: Path, database: Database, monkeypatch: pytest.MonkeyPatch
) -> Upgraded:
    _insert_old_rows(database)
    before = _snapshot(database)
    monkeypatch.setattr(db, "MIGRATIONS_DIR", upgrade_migrations)
    return Upgraded(database, apply_migrations(database), before)


def _insert(database: Database, table: str, **values: object) -> None:
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    database.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(values.values()))


def _insert_correlation(
    database: Database, correlation_id: str, kind: str, raw_id: str, **extra: object
) -> None:
    values: dict[str, object] = {
        "correlation_id": correlation_id,
        "batch_id": "b1",
        "kind": kind,
        "anchor_raw_id": raw_id,
        "status": "unmatched",
        "candidate_count": 0,
        "components_json": "{}",
        "fingerprint_support": 0,
        "is_current": 1,
    }
    _insert(database, "correlations", **{**values, **extra})


def _insert_event(database: Database, event_id: str, event_type: str, **extra: object) -> None:
    values: dict[str, object] = {
        "event_id": event_id,
        "batch_id": "b1",
        "event_type": event_type,
        "anchor_raw_id": "r1",
        "started_at": _TIME,
        "started_at_ms": 1,
        "ended_at": _ENDED_TIME,
        "ended_at_ms": 2,
        "details_json": "{}",
        "detected_at": _DETECTED_TIME,
        "is_current": 1,
    }
    _insert(database, "events", **{**values, **extra})


def _insert_disposition(database: Database, disposition_id: str, event_id: str) -> None:
    _insert(
        database,
        "event_dispositions",
        disposition_id=disposition_id,
        event_id=event_id,
        seq=1,
        previous_status="pending",
        new_status="confirmed",
        operator_role="duty_operator",
        note="合成資料",
        disposed_at=_TIME,
    )


def _insert_old_rows(database: Database) -> None:
    # 直接寫 SQL 而不走管線，管線的 INSERT 日後改變時本測試仍代表舊版資料
    _insert(
        database,
        "ingest_batches",
        batch_id="b1",
        content_sha256="sha",
        source_name="synthetic",
        message_count=1,
        landed_at=_TIME,
    )
    for seq, raw_id in enumerate(("r1", "r2"), start=1):
        _insert(
            database,
            "raw_messages",
            raw_id=raw_id,
            batch_id="b1",
            seq=seq,
            source="ais",
            received_at=_TIME,
            content_hash=f"hash-{raw_id}",
            payload="{}",
            landed_at=_TIME,
        )
        _insert(
            database,
            "normalized_messages",
            raw_id=raw_id,
            batch_id="b1",
            source="ais",
            content_hash=f"hash-{raw_id}",
            late_arrival=0,
            format_normalized=0,
            fields_json="{}",
        )
    # 所有可空欄位都給彼此不同的值，重建時漏搬或錯置欄位才會被發現
    _insert_correlation(
        database,
        "c1",
        "rf_ais",
        "r1",
        matched_raw_id="r2",
        mmsi="000000001",
        status="matched",
        candidate_count=3,
        time_delta_ms=1200,
        distance_m=45.5,
        gate_m=500.0,
        confidence=0.875,
        confidence_level="high",
        components_json='{"time": 0.5}',
        fingerprint_mmsi="000000002",
        fingerprint_support=4,
        fingerprint_share=0.625,
    )
    _insert_correlation(database, "c2", "ais_track", "r1")
    _insert_event(
        database,
        "e1",
        "dark_target",
        status="confirmed",
        mmsi="000000001",
        lat=1.5,
        lon=2.5,
        position_uncertainty_m=30.0,
        confidence=0.75,
    )
    _insert_event(database, "e2", "ais_gap", lat=3.5, lon=4.5)
    for correlation_id, role in (("c1", "subject"), ("c2", "evidence")):
        _insert(
            database,
            "event_correlations",
            event_id="e1",
            correlation_id=correlation_id,
            role=role,
        )
    _insert_disposition(database, "d1", "e1")


def _snapshot(database: Database) -> Rows:
    return {
        table: database.fetch_all(f"SELECT * FROM {table} ORDER BY {order}")
        for table, order in _PRESERVED.items()
    }


def test_applies_only_the_new_version_once(upgraded: Upgraded) -> None:
    assert upgraded.applied == [_VERSION]
    assert apply_migrations(upgraded.database) == []


def test_existing_rows_are_preserved(upgraded: Upgraded) -> None:
    expected = dict(upgraded.before)
    expected["events"] = [{**row, "station_id": None} for row in expected["events"]]

    assert all(upgraded.before.values())
    assert _snapshot(upgraded.database) == expected


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE event_dispositions SET note = 'x'",
        "DELETE FROM event_dispositions",
        "UPDATE raw_messages SET payload = 'x'",
        "DELETE FROM raw_messages",
    ],
)
def test_append_only_tables_stay_protected(upgraded: Upgraded, sql: str) -> None:
    with pytest.raises(Exception, match="僅允許新增"):
        upgraded.database.execute(sql)


def test_references_to_missing_events_are_rejected(upgraded: Upgraded) -> None:
    database = upgraded.database
    with pytest.raises(Exception, match="(?i)foreign key"):
        _insert_disposition(database, "d2", "missing")
    with pytest.raises(Exception, match="(?i)foreign key"):
        _insert(
            database,
            "event_correlations",
            event_id="missing",
            correlation_id="c1",
            role="subject",
        )
    if database.dialect == "sqlite":
        assert database.fetch_all("PRAGMA foreign_key_check") == []


def test_station_events_can_be_stored(upgraded: Upgraded) -> None:
    database = upgraded.database
    _insert_correlation(database, "c3", "station_heartbeat", "r1")
    _insert_event(
        database, "e3", "station_degraded", lat=None, lon=None, station_id="station-1"
    )

    stored = database.fetch_all(
        "SELECT status, lat, lon, station_id FROM events WHERE event_id = ?", ("e3",)
    )
    assert stored == [{"status": "pending", "lat": None, "lon": None, "station_id": "station-1"}]


def test_other_constraints_still_apply(upgraded: Upgraded) -> None:
    database = upgraded.database
    with pytest.raises(Exception, match="(?i)check constraint"):
        _insert_correlation(database, "c3", "unknown", "r1")
    with pytest.raises(Exception, match="(?i)check constraint"):
        _insert_event(database, "e3", "unknown")
    with pytest.raises(Exception, match="(?i)unique"):
        _insert_correlation(database, "c3", "rf_ais", "r1")
    with pytest.raises(Exception, match="(?i)unique"):
        _insert_event(database, "e3", "dark_target")


def test_indexes_exist(upgraded: Upgraded) -> None:
    database = upgraded.database
    sql = (
        "SELECT name FROM sqlite_master WHERE type = 'index'"
        if database.dialect == "sqlite"
        else "SELECT indexname AS name FROM pg_indexes WHERE schemaname = current_schema()"
    )
    names = {row["name"] for row in database.fetch_all(sql)}

    assert {"correlations_batch", "events_batch", "events_status"} <= names
