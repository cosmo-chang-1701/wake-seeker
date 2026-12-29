"""升級到證據快照版本：舊稽核紀錄原封不動，唯讀保護仍在。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from api import db
from api.db import Database, apply_migrations
from api.tests.test_migration_station_events import _copy_migrations, _insert, _insert_old_rows

_PREVIOUS_VERSION = "0007_station_events"
_VERSION = "0008_disposition_evidence"
_SELECT = "SELECT * FROM event_dispositions ORDER BY disposition_id"


@dataclass(frozen=True)
class Upgraded:
    database: Database
    applied: list[str]
    before: list[dict[str, Any]]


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
    before = database.fetch_all(_SELECT)
    monkeypatch.setattr(db, "MIGRATIONS_DIR", upgrade_migrations)
    return Upgraded(database, apply_migrations(database), before)


def test_old_audit_rows_gain_only_a_null_snapshot(upgraded: Upgraded) -> None:
    assert upgraded.applied == [_VERSION]
    assert apply_migrations(upgraded.database) == []
    assert upgraded.before
    assert upgraded.database.fetch_all(_SELECT) == [
        {**row, "evidence_json": None} for row in upgraded.before
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE event_dispositions SET evidence_json = '{}'",
        "UPDATE event_dispositions SET note = 'x'",
        "DELETE FROM event_dispositions",
    ],
)
def test_audit_table_stays_append_only(upgraded: Upgraded, sql: str) -> None:
    with pytest.raises(Exception, match="僅允許新增"):
        upgraded.database.execute(sql)


def test_new_rows_can_store_a_snapshot(upgraded: Upgraded) -> None:
    database = upgraded.database
    _insert(
        database,
        "event_dispositions",
        disposition_id="d2",
        event_id="e1",
        seq=2,
        previous_status="confirmed",
        new_status="monitoring",
        operator_role="duty_operator",
        note="合成資料",
        disposed_at="2026-01-02T00:00:00.000Z",
        evidence_json='{"version":1}',
    )

    stored = database.fetch_all(
        "SELECT evidence_json FROM event_dispositions WHERE disposition_id = ?", ("d2",)
    )
    assert stored == [{"evidence_json": '{"version":1}'}]
