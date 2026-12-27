"""兩條連線同時使用同一資料庫時的保證。"""

import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from api.db import Database, connect
from api.pipeline import runner
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch
from api.pipeline.runner import PipelineBusyError, run_landing, run_pipeline
from api.tests.factories import ais, make_batch, message

CONFIG = load_pipeline_config()
_INSERT = "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)"
_COUNT = "SELECT COUNT(*) AS total FROM schema_migrations"


@pytest.fixture
def other(database: Database) -> Iterator[Database]:
    """指向同一資料庫的第二條連線。"""
    if database.dialect == "sqlite":
        path = database.fetch_all("PRAGMA database_list")[0]["file"]
        second = connect(f"sqlite:///{path}")
    else:
        schema = database.fetch_all("SELECT current_schema() AS name")[0]["name"]
        second = connect(os.environ["TEST_DATABASE_URL"], search_path=schema)
    try:
        yield second
    finally:
        second.close()


def _batch(tmp_path: Path) -> RawBatch:
    return make_batch(tmp_path, [message("ais", ais(), "2026-01-01T00:00:05.000Z")])


def _total(database: Database) -> int:
    return int(database.fetch_all(_COUNT)[0]["total"])


def test_snapshot_hides_later_commits(database: Database, other: Database) -> None:
    if database.dialect == "sqlite":
        pytest.skip("SQLite 讀取中的快照會擋下其他連線的提交，無法在單一執行緒重現")
    with database.snapshot():
        before = _total(database)
        other.execute(_INSERT, ("9999_test", "x"))
        assert _total(database) == before
    assert _total(database) == before + 1


def test_snapshot_opens_while_another_connection_is_writing(
    database: Database, other: Database
) -> None:
    before = _total(database)
    with other.transaction():
        other.execute(_INSERT, ("9999_test", "x"))
        with database.snapshot():
            assert _total(database) == before


def test_snapshot_keeps_nesting_and_ends_cleanly(database: Database) -> None:
    with pytest.raises(ValueError, match="中斷"):
        with database.snapshot():
            with database.transaction():
                _total(database)
            raise ValueError("中斷")

    with database.transaction():
        database.execute(_INSERT, ("9999_test", "x"))


@pytest.mark.parametrize("outer", ["transaction", "snapshot"])
def test_snapshot_inside_open_transaction_is_rejected(database: Database, outer: str) -> None:
    with getattr(database, outer)():
        with pytest.raises(RuntimeError, match="已在交易中"):
            with database.snapshot():
                pass


def test_lock_is_exclusive_across_and_within_connections(
    database: Database, other: Database
) -> None:
    with database.exclusive("pipeline") as first:
        with database.exclusive("pipeline") as again, other.exclusive("pipeline") as second:
            assert (first, again, second) == (True, False, False)
        # 內層未取得者離開時不可釋放外層的鎖
        with other.exclusive("pipeline") as still_held:
            assert still_held is False
    with other.exclusive("pipeline") as released:
        assert released is True


def test_busy_pipeline_writes_no_run(
    database: Database, other: Database, tmp_path: Path
) -> None:
    batch = _batch(tmp_path)
    with database.exclusive("pipeline"):
        with pytest.raises(PipelineBusyError):
            run_pipeline(other, batch, CONFIG)

    assert other.fetch_all("SELECT stage FROM pipeline_runs") == []


def test_lock_is_free_after_a_stage_fails(
    database: Database, other: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object) -> None:
        raise RuntimeError("模擬失敗")

    monkeypatch.setattr(runner, "land_batch", fail)
    with pytest.raises(RuntimeError, match="模擬失敗"):
        run_landing(database, _batch(tmp_path))

    with other.exclusive("pipeline") as acquired:
        assert acquired is True


def test_sqlite_connection_works_in_another_thread(database: Database) -> None:
    if database.dialect != "sqlite":
        pytest.skip("僅 SQLite 有執行緒檢查")
    results: list[int] = []
    thread = threading.Thread(target=lambda: results.append(_total(database)))
    thread.start()
    thread.join()

    assert results == [_total(database)]
