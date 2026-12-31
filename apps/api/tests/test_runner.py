import sqlite3
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest

from api.db import Database
from api.pipeline import dedupe_validate, normalize, runner
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch
from api.pipeline.runner import rerun_batch, run_landing, run_pipeline, run_single_stage
from api.tests.factories import (
    ais,
    heartbeat,
    make_batch,
    message,
    rerun_counts,
    rf,
    table_counts,
)

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T00:00:05.000Z"


def _batch(tmp_path: Path) -> RawBatch:
    return make_batch(
        tmp_path,
        [
            message("heartbeat", heartbeat(), _RECEIVED),
            message("ais", ais(), _RECEIVED),
            message("ais", ais(), _RECEIVED),
            message("ais", ais(sog=None), _RECEIVED),
            message("rf", rf(), _RECEIVED),
        ],
    )


def _runs(database: Database) -> list[tuple[str, str, int]]:
    rows = database.fetch_all("SELECT stage, status, run_seq FROM pipeline_runs ORDER BY run_seq")
    return [(row["stage"], row["status"], row["run_seq"]) for row in rows]


def test_reruns_leave_row_counts_unchanged(database: Database, tmp_path: Path) -> None:
    batch = _batch(tmp_path)
    first = run_pipeline(database, batch, CONFIG)
    expected = rerun_counts(database)

    second = run_pipeline(database, batch, CONFIG)
    run_landing(database, batch)
    run_single_stage(database, "normalize", batch.batch_id, CONFIG)
    run_single_stage(database, "dedupe_validate", batch.batch_id, CONFIG)
    run_single_stage(database, "enrich_correlate", batch.batch_id, CONFIG)
    run_single_stage(database, "serve", batch.batch_id, CONFIG)

    assert rerun_counts(database) == expected
    assert first.run_id != second.run_id
    assert [stage.counts.new_count for stage in first.stages] == [5, 5, 4, 1, 0]
    assert [stage.counts.new_count for stage in second.stages] == [0, 0, 0, 0, 0]
    assert [run[2] for run in _runs(database)] == list(range(1, 16))


@pytest.mark.parametrize(
    ("stage", "module", "function"),
    [
        # 兩者皆在該階段已寫入部分資料後才中斷
        ("normalize", normalize, "count_rows"),
        ("dedupe_validate", dedupe_validate, "_write_quarantine"),
    ],
)
def test_failed_stage_rolls_back_and_can_rerun(
    database: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
    module: object,
    function: str,
) -> None:
    batch = _batch(tmp_path)
    original = getattr(module, function)
    calls: list[None] = []

    def explode(*args: object) -> object:
        calls.append(None)
        # normalize 的第一次計數發生在寫入前
        if function == "count_rows" and len(calls) == 1:
            return original(*args)
        raise RuntimeError("中途失敗")

    monkeypatch.setattr(module, function, explode)
    with pytest.raises(RuntimeError, match="中途失敗"):
        run_pipeline(database, batch, CONFIG)

    counts = table_counts(database)
    failed_table = "normalized_messages" if stage == "normalize" else "deduped_messages"
    assert counts[failed_table] == 0
    assert counts["ais_positions"] == 0
    assert _runs(database)[-1][:2] == (stage, "failed")
    error = database.fetch_all("SELECT error FROM pipeline_runs WHERE status = 'failed'")
    assert error == [{"error": "RuntimeError: 中途失敗"}]

    monkeypatch.setattr(module, function, original)
    if stage == "normalize":
        run_single_stage(database, "normalize", batch.batch_id, CONFIG)
        run_single_stage(database, "dedupe_validate", batch.batch_id, CONFIG)
    else:
        run_single_stage(database, "dedupe_validate", batch.batch_id, CONFIG)
    counts = table_counts(database)
    assert (counts["normalized_messages"], counts["deduped_messages"]) == (5, 4)
    assert (counts["ais_positions"], counts["quarantine"]) == (1, 1)


def _statuses(database: Database) -> list[dict[str, object]]:
    return database.fetch_all(
        "SELECT raw_id, validation_status FROM deduped_messages ORDER BY raw_id"
    )


@pytest.mark.parametrize("failure", ["interrupt", "constraint"])
def test_stage_data_is_rolled_back_when_no_success_record_is_written(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    batch = _batch(tmp_path)
    run_pipeline(database, batch, CONFIG)
    counts, statuses = table_counts(database), _statuses(database)
    runs = _runs(database)
    # 重跑時唯一的合格定位（12 節）改判隔離，資料若已提交即可觀察到
    strict = replace(CONFIG, sog_max=10.0)
    expected: tuple[type[BaseException], ...]

    with monkeypatch.context() as patched:
        if failure == "interrupt":
            stage = runner.dedupe_and_validate_batch

            def interrupt_after_stage(*args: object) -> None:
                stage(*args)
                raise KeyboardInterrupt

            patched.setattr(runner, "dedupe_and_validate_batch", interrupt_after_stage)
            expected = (KeyboardInterrupt,)
        else:
            # 首次匯入已占用該批次該階段的成功列，重跑的成功紀錄違反限制，失敗紀錄則不受限
            database.execute(
                "CREATE UNIQUE INDEX one_success ON pipeline_runs (batch_id, stage)"
                " WHERE status = 'success'"
            )
            expected = (sqlite3.IntegrityError, psycopg.IntegrityError)
        with pytest.raises(expected) as raised:
            run_single_stage(database, "dedupe_validate", batch.batch_id, strict)

    assert (table_counts(database), _statuses(database)) == (counts, statuses)
    errors = database.fetch_all("SELECT error FROM pipeline_runs WHERE status = 'failed'")
    if failure == "interrupt":
        assert (_runs(database), errors) == (runs, [])
    else:
        assert _runs(database) == [*runs, ("dedupe_validate", "failed", len(runs) + 1)]
        assert errors == [{"error": f"{type(raised.value).__name__}: {raised.value}"}]

    # 同一連線須仍可使用
    database.execute("DROP INDEX IF EXISTS one_success")
    run_single_stage(database, "dedupe_validate", batch.batch_id, strict)

    assert table_counts(database)["ais_positions"] == 0
    assert _runs(database)[-1][:2] == ("dedupe_validate", "success")


def test_unknown_batch_is_recorded_as_failed(database: Database) -> None:
    with pytest.raises(LookupError):
        run_single_stage(database, "normalize", "batch-missing", CONFIG)

    assert _runs(database) == [("normalize", "failed", 1)]


def test_rerun_batch_processes_a_landed_batch_under_one_run_id(
    database: Database, tmp_path: Path
) -> None:
    batch = _batch(tmp_path)
    run_landing(database, batch)

    result = rerun_batch(database, batch.batch_id, CONFIG)
    expected = rerun_counts(database)
    repeated = rerun_batch(database, batch.batch_id, CONFIG)

    assert rerun_counts(database) == expected
    for run in (result, repeated):
        rows = database.fetch_all(
            "SELECT stage, status FROM pipeline_runs WHERE run_id = ? ORDER BY run_seq",
            (run.run_id,),
        )
        assert [(row["stage"], row["status"]) for row in rows] == [
            (stage, "success")
            for stage in ("normalize", "dedupe_validate", "enrich_correlate", "serve")
        ]


def test_rerun_of_unknown_batch_is_rejected(database: Database) -> None:
    with pytest.raises(LookupError):
        rerun_batch(database, "batch-missing", CONFIG)

    assert _runs(database) == [("normalize", "failed", 1)]
