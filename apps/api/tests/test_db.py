from collections.abc import Sequence
from pathlib import Path

import psycopg
import pytest

from api.db import Database, apply_migrations, connect, database_url_from_env
from api.pipeline.landing import land_batch
from api.tests.factories import ais, make_batch, message


def test_migrations_apply_once(database: Database) -> None:
    assert apply_migrations(database) == []
    versions = database.fetch_all("SELECT version FROM schema_migrations ORDER BY version")
    assert [row["version"] for row in versions] == [
        "0001_schema",
        "0002_raw_messages_append_only",
        "0003_correlation",
        "0004_events",
        "0005_event_dispositions",
        "0006_event_dispositions_append_only",
        "0007_station_events",
        "0008_disposition_evidence",
        "0009_inference_records_per_run",
        "0010_ontology_tracks",
        "0011_track_lineage_append_only",
        "0012_fusion_predictions",
        "0013_fusion_inference_append_only",
        "0014_workflow_coa",
        "0015_workflow_audit_append_only",
        "0016_ais_runtime_mode",
        "0017_ais_mode_audit_append_only",
    ]


def test_current_database_runs_no_ddl(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    statements: list[str] = []
    execute = database.execute

    def record(sql: str, params: Sequence[object] = ()) -> int:
        statements.append(sql)
        return execute(sql, params)

    monkeypatch.setattr(database, "execute", record)

    assert apply_migrations(database) == []
    assert [sql for sql in statements if "CREATE" in sql.upper()] == []


def test_insufficient_privilege_during_migration_is_explained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = connect(f"sqlite:///{tmp_path / 'outdated.db'}")

    def deny(sql: str, params: Sequence[object] = ()) -> int:
        raise psycopg.errors.InsufficientPrivilege("permission denied for schema public")

    monkeypatch.setattr(database, "execute", deny)
    try:
        with pytest.raises(RuntimeError, match="不是最新版本.*python -m api.db_setup"):
            apply_migrations(database)
    finally:
        database.close()


@pytest.mark.parametrize(
    "sql",
    ["UPDATE raw_messages SET payload = 'x'", "DELETE FROM raw_messages"],
)
def test_raw_messages_are_immutable(database: Database, tmp_path: Path, sql: str) -> None:
    land_batch(database, make_batch(tmp_path, [message("ais", ais(), "2026-01-01T00:00:01.000Z")]))

    with pytest.raises(Exception, match="僅允許新增"):
        database.execute(sql)
    assert database.fetch_all("SELECT payload FROM raw_messages")[0]["payload"] != "x"


def test_sqlite_replace_cannot_rewrite_raw_messages(database: Database, tmp_path: Path) -> None:
    if database.dialect != "sqlite":
        pytest.skip("INSERT OR REPLACE 是 SQLite 語法")
    land_batch(database, make_batch(tmp_path, [message("ais", ais(), "2026-01-01T00:00:01.000Z")]))
    (before,) = database.fetch_all("SELECT * FROM raw_messages")
    changed = before | {"payload": "x"}

    # REPLACE 隱含的刪除須開啟 recursive_triggers 才會觸發唯讀保護
    with pytest.raises(Exception, match="僅允許新增"):
        database.execute(
            f"INSERT OR REPLACE INTO raw_messages ({', '.join(changed)})"
            f" VALUES ({', '.join('?' for _ in changed)})",
            tuple(changed.values()),
        )
    assert database.fetch_all("SELECT * FROM raw_messages") == [before]


def test_raw_messages_reject_truncate(database: Database, tmp_path: Path) -> None:
    if database.dialect != "postgresql":
        pytest.skip("SQLite 沒有 TRUNCATE")
    land_batch(database, make_batch(tmp_path, [message("ais", ais(), "2026-01-01T00:00:01.000Z")]))

    # 不加 CASCADE 時外鍵檢查會先擋下，驗證不到 trigger
    with pytest.raises(Exception, match="raw_messages 僅允許新增"):
        database.execute("TRUNCATE raw_messages CASCADE")
    assert database.fetch_all("SELECT COUNT(*) AS total FROM raw_messages") == [{"total": 1}]


def test_transaction_rolls_back_including_nested(database: Database) -> None:
    insert = "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)"
    with pytest.raises(RuntimeError):
        with database.transaction():
            with database.transaction():
                database.execute(insert, ("9999_test", "x"))
            raise RuntimeError("中斷")

    assert database.fetch_all(
        "SELECT version FROM schema_migrations WHERE version = ?", ("9999_test",)
    ) == []


@pytest.mark.parametrize("url", ["", "mysql://localhost/x", "sqlite://", "harbor.db"])
def test_unknown_url_never_falls_back(url: str) -> None:
    with pytest.raises(ValueError):
        connect(url)


def test_database_url_must_be_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        database_url_from_env()
