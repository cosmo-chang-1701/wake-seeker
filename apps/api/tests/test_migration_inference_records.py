"""升級到逐次推論紀錄版本：舊紀錄依時間補上序號，其餘欄位原封不動。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from api import db
from api.db import Database, apply_migrations
from api.tests.test_migration_station_events import _copy_migrations, _insert, _insert_old_rows

_PREVIOUS_VERSION = "0008_disposition_evidence"
_VERSION = "0009_inference_records_per_run"
_SELECT = "SELECT * FROM inference_records ORDER BY inference_id"
_ACL = (
    "SELECT CAST(relacl AS TEXT) AS acl FROM pg_class"
    " WHERE oid = to_regclass('inference_records')"
)
_TABLE_INFO = "PRAGMA table_info(inference_records)"
_EARLY = "2026-01-01T00:00:00.000Z"
_LATE = "2026-01-02T00:00:00.000Z"


@dataclass(frozen=True)
class Upgraded:
    database: Database
    applied: list[str]
    before: list[dict[str, Any]]
    acl_before: list[dict[str, Any]]
    columns_before: list[dict[str, Any]]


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
    _insert_old_inferences(database)
    before = database.fetch_all(_SELECT)
    acl_before: list[dict[str, Any]] = []
    columns_before: list[dict[str, Any]] = []
    if database.dialect == "sqlite":
        columns_before = database.fetch_all(_TABLE_INFO)
    else:
        # 給一項可辨識的授權，確認升級沒有重建資料表而弄丟權限
        database.execute("GRANT SELECT ON inference_records TO PUBLIC")
        acl_before = database.fetch_all(_ACL)
    monkeypatch.setattr(db, "MIGRATIONS_DIR", upgrade_migrations)
    return Upgraded(database, apply_migrations(database), before, acl_before, columns_before)


def _insert_inference(database: Database, inference_id: str, **extra: object) -> None:
    values: dict[str, object] = {
        "inference_id": inference_id,
        "batch_id": "b1",
        "raw_id": "r1",
        "model_name": "m",
        "model_version": "1",
        "feature_version": "f1",
        "features_hash": "h1",
        "label": "noise",
        "probabilities_json": "{}",
        "duration_ms": 1.0,
        "inferred_at": _EARLY,
    }
    _insert(database, "inference_records", **{**values, **extra})


def _insert_old_inferences(database: Database) -> None:
    # 代號順序刻意與時間順序相反，序號若未依時間編排即可察覺
    _insert_inference(
        database,
        "inf-a",
        features_hash="h2",
        label="unknown_target",
        probabilities_json='{"noise": 0.25}',
        duration_ms=2.5,
        inferred_at=_LATE,
    )
    _insert_inference(database, "inf-b")
    # 其餘分組各自從 1 起算
    _insert_inference(database, "inf-c", raw_id="r2")
    _insert_inference(database, "inf-d", model_name="other", inferred_at=_LATE)
    _insert_inference(database, "inf-e", model_version="2", inferred_at=_LATE)
    _insert_inference(database, "inf-f", feature_version="f2", inferred_at=_LATE)


def test_old_rows_keep_their_columns_and_are_numbered_by_time(upgraded: Upgraded) -> None:
    assert upgraded.applied == [_VERSION]
    assert apply_migrations(upgraded.database) == []
    sequences = {"inf-a": 2, "inf-b": 1, "inf-c": 1, "inf-d": 1, "inf-e": 1, "inf-f": 1}
    assert upgraded.database.fetch_all(_SELECT) == [
        {**row, "inference_seq": sequences[row["inference_id"]]} for row in upgraded.before
    ]


def test_batch_index_and_named_constraint_exist(upgraded: Upgraded) -> None:
    database = upgraded.database
    if database.dialect == "sqlite":
        names = {
            row["name"]
            for row in database.fetch_all("SELECT name FROM sqlite_master WHERE type = 'index'")
        }
        (table,) = database.fetch_all(
            "SELECT sql FROM sqlite_master WHERE name = 'inference_records'"
        )
        assert "CONSTRAINT inference_records_seq_key UNIQUE" in " ".join(table["sql"].split())
    else:
        names = {
            row["name"]
            for row in database.fetch_all(
                "SELECT indexname AS name FROM pg_indexes WHERE schemaname = current_schema()"
            )
        }
        assert "inference_records_seq_key" in names

    assert "inference_records_batch" in names


def test_batch_index_covers_the_batch_column(upgraded: Upgraded) -> None:
    database = upgraded.database
    sql = (
        "PRAGMA index_info(inference_records_batch)"
        if database.dialect == "sqlite"
        else "SELECT a.attname AS name FROM pg_index i JOIN pg_attribute a"
        " ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)"
        " WHERE i.indexrelid = to_regclass('inference_records_batch')"
        " AND i.indrelid = to_regclass('inference_records')"
    )

    assert [row["name"] for row in database.fetch_all(sql)] == ["batch_id"]


def test_rebuilt_table_only_gains_the_sequence_column(upgraded: Upgraded) -> None:
    if upgraded.database.dialect != "sqlite":
        pytest.skip("僅 SQLite 重建資料表")
    sequence = {
        "cid": len(upgraded.columns_before),
        "name": "inference_seq",
        "type": "INTEGER",
        "notnull": 1,
        "dflt_value": None,
        "pk": 0,
    }

    assert upgraded.columns_before
    assert upgraded.database.fetch_all(_TABLE_INFO) == [*upgraded.columns_before, sequence]


def test_used_features_hash_is_accepted_with_a_new_sequence(upgraded: Upgraded) -> None:
    database = upgraded.database

    _insert_inference(database, "inf-g", inference_seq=3)

    stored = database.fetch_all(
        "SELECT inference_seq FROM inference_records WHERE features_hash = ?"
        " AND raw_id = ? AND model_name = ? AND model_version = ? AND feature_version = ?"
        " ORDER BY inference_seq",
        ("h1", "r1", "m", "1", "f1"),
    )
    assert [row["inference_seq"] for row in stored] == [1, 3]


@pytest.mark.parametrize(
    ("values", "error"),
    [
        ({"inference_seq": 1, "features_hash": "h3"}, "(?i)unique"),
        ({"inference_seq": None}, "(?i)not.null"),
        ({"inference_seq": 3, "label": "unknown"}, "(?i)check constraint"),
        ({"inference_seq": 3, "raw_id": "missing"}, "(?i)foreign key"),
    ],
    ids=["duplicate-sequence", "missing-sequence", "label", "raw-id"],
)
def test_constraints_reject_bad_rows(
    upgraded: Upgraded, values: dict[str, object], error: str
) -> None:
    with pytest.raises(Exception, match=error):
        _insert_inference(upgraded.database, "inf-g", **values)


def test_existing_grants_survive(upgraded: Upgraded) -> None:
    if upgraded.database.dialect != "postgresql":
        pytest.skip("SQLite 沒有授權")

    assert upgraded.database.fetch_all(_ACL) == upgraded.acl_before
