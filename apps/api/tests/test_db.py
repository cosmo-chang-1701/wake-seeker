from pathlib import Path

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
    ]


@pytest.mark.parametrize(
    "sql",
    ["UPDATE raw_messages SET payload = 'x'", "DELETE FROM raw_messages"],
)
def test_raw_messages_are_immutable(database: Database, tmp_path: Path, sql: str) -> None:
    land_batch(database, make_batch(tmp_path, [message("ais", ais(), "2026-01-01T00:00:01.000Z")]))

    with pytest.raises(Exception, match="僅允許新增"):
        database.execute(sql)
    assert database.fetch_all("SELECT payload FROM raw_messages")[0]["payload"] != "x"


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
