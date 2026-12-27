"""兩條連線同時使用同一資料庫時的保證。"""

import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from api import dispositions
from api.db import Database, connect
from api.errors import ApiError
from api.pipeline import runner
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch
from api.pipeline.runner import PipelineBusyError, run_landing, run_pipeline
from api.schemas.events import DispositionRecord, DispositionRequest
from api.tests.factories import ais, make_batch, message, rf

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


def test_overlapping_dispositions_let_exactly_one_win(
    database: Database, other: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    received = "2026-01-01T00:00:05.000Z"
    dark = rf(timestamp="2026-01-01T05:00:00Z", signal_strength_dbm=-70.0)
    messages = [message("ais", ais(), received), message("rf", dark, received)]
    run_pipeline(database, make_batch(tmp_path, messages), CONFIG)
    event_id = str(database.fetch_all("SELECT event_id FROM events")[0]["event_id"])

    paused, resume, second_started = threading.Event(), threading.Event(), threading.Event()
    insert_record = dispositions._insert_record

    def pause_first(
        connection: Database, target: str, request: DispositionRequest
    ) -> DispositionRecord:
        if connection is database:
            paused.set()
            assert resume.wait(10)
        return insert_record(connection, target, request)

    monkeypatch.setattr(dispositions, "_insert_record", pause_first)
    outcomes: dict[str, str] = {}

    def dispose(connection: Database, status: str) -> None:
        request = DispositionRequest.model_validate(
            {"status": status, "expected_status": "pending", "operator_role": "duty_operator"}
        )
        if connection is other:
            second_started.set()
        try:
            dispositions.record_disposition(connection, event_id, request)
            outcomes[status] = "success"
        except ApiError as error:
            outcomes[status] = f"{error.status_code} {error.code}"

    first = threading.Thread(target=dispose, args=(database, "confirmed"))
    second = threading.Thread(target=dispose, args=(other, "false_positive"))
    first.start()
    try:
        assert paused.wait(10)
        second.start()
        assert second_started.wait(10)
        # 第一筆尚未提交時第二筆必須被擋住，否則兩者並未真正重疊
        second.join(0.5)
        assert second.is_alive()
    finally:
        resume.set()
        first.join(10)
        if second.ident is not None:
            second.join(10)

    assert outcomes == {"confirmed": "success", "false_positive": "409 event_status_conflict"}
    assert database.fetch_all("SELECT status FROM events WHERE event_id = ?", (event_id,)) == [
        {"status": "confirmed"}
    ]
    assert database.fetch_all("SELECT new_status FROM event_dispositions") == [
        {"new_status": "confirmed"}
    ]
