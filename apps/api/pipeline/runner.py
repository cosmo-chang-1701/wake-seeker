"""依序執行各階段，並將每次結果寫入 pipeline_runs。"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Literal

from api.db import Database
from api.pipeline.config import PipelineConfig
from api.pipeline.dedupe_validate import dedupe_and_validate_batch
from api.pipeline.enrich_correlate import enrich_correlate_batch
from api.pipeline.landing import land_batch
from api.pipeline.messages import RawBatch, StageCounts
from api.pipeline.normalize import normalize_batch
from api.pipeline.serve import serve_batch
from api.pipeline.timeutil import now_text

StageName = Literal["landing", "normalize", "dedupe_validate", "enrich_correlate", "serve"]
_Stage = tuple[StageName, Callable[[], StageCounts]]
_PIPELINE_LOCK = "pipeline"


class PipelineBusyError(RuntimeError):
    """同一資料庫已有管線在執行。"""


@dataclass(frozen=True)
class StageResult:
    stage: StageName
    counts: StageCounts
    duration_ms: int


@dataclass(frozen=True)
class PipelineRunResult:
    run_id: str
    batch_id: str
    stages: list[StageResult]


def run_pipeline(database: Database, batch: RawBatch, config: PipelineConfig) -> PipelineRunResult:
    return _run(
        database,
        batch.batch_id,
        [
            ("landing", partial(land_batch, database, batch)),
            *_processing_stages(database, batch.batch_id, config),
        ],
    )


def rerun_batch(database: Database, batch_id: str, config: PipelineConfig) -> PipelineRunResult:
    """對已落地的批次重跑落地之後的所有階段。"""
    return _run(database, batch_id, _processing_stages(database, batch_id, config))


def _processing_stages(database: Database, batch_id: str, config: PipelineConfig) -> list[_Stage]:
    return [
        ("normalize", partial(normalize_batch, database, batch_id, config)),
        ("dedupe_validate", partial(dedupe_and_validate_batch, database, batch_id, config)),
        ("enrich_correlate", partial(enrich_correlate_batch, database, batch_id, config)),
        ("serve", partial(serve_batch, database, batch_id, config)),
    ]


def run_landing(database: Database, batch: RawBatch) -> PipelineRunResult:
    return _run(database, batch.batch_id, [("landing", partial(land_batch, database, batch))])


def run_single_stage(
    database: Database,
    stage: Literal["normalize", "dedupe_validate", "enrich_correlate", "serve"],
    batch_id: str,
    config: PipelineConfig,
) -> PipelineRunResult:
    stages = dict(_processing_stages(database, batch_id, config))
    if stage not in stages:
        raise ValueError(f"不支援單獨執行的階段：{stage}")
    return _run(database, batch_id, [(stage, stages[stage])])


def _run(database: Database, batch_id: str, stages: list[_Stage]) -> PipelineRunResult:
    run_id = str(uuid.uuid4())
    # 整次執行持鎖：避免兩次執行的階段交錯，run_seq 的 MAX + 1 也才不會撞號
    with database.exclusive(_PIPELINE_LOCK) as acquired:
        if not acquired:
            raise PipelineBusyError("另一個管線正在執行中，請稍後再試")
        results = [_run_stage(database, run_id, batch_id, name, call) for name, call in stages]
    return PipelineRunResult(run_id=run_id, batch_id=batch_id, stages=results)


def _run_stage(
    database: Database,
    run_id: str,
    batch_id: str,
    stage: StageName,
    call: Callable[[], StageCounts],
) -> StageResult:
    started_at = now_text()
    started = time.monotonic()

    def elapsed_ms() -> int:
        return int((time.monotonic() - started) * 1000)

    try:
        # 階段資料與成功紀錄須一起提交，否則紀錄寫入失敗時會留下沒有執行紀錄的資料；
        # 階段函式自己的交易在此成為 savepoint
        with database.transaction():
            counts = call()
            # 紀錄須在提交前寫入，故 duration_ms 與 finished_at 都不含最後一次提交的時間
            duration_ms = elapsed_ms()
            _insert_run(
                database, (run_id, stage), batch_id, counts, (duration_ms, started_at), None
            )
    except Exception as error:
        message = f"{type(error).__name__}: {error}".replace("\x00", "")
        try:
            # 階段交易已回滾，失敗紀錄另開交易寫入
            with database.transaction():
                _insert_run(
                    database,
                    (run_id, stage),
                    batch_id,
                    StageCounts(0, 0, 0),
                    (elapsed_ms(), started_at),
                    message,
                )
        except Exception as record_error:
            # 連紀錄都寫不進去時（例如連線中斷）仍須拋出原始錯誤
            error.add_note(f"失敗紀錄寫入失敗：{record_error}")
        raise
    return StageResult(stage=stage, counts=counts, duration_ms=duration_ms)


def _insert_run(
    database: Database,
    key: tuple[str, StageName],
    batch_id: str,
    counts: StageCounts,
    timing: tuple[int, str],
    error: str | None,
) -> None:
    """不自行開交易，由呼叫端決定紀錄與哪些寫入一起提交。"""
    run_id, stage = key
    duration_ms, started_at = timing
    database.execute(
        "INSERT INTO pipeline_runs"
        " (run_id, stage, run_seq, batch_id, status, input_count, output_count,"
        " new_count, duration_ms, error, started_at, finished_at)"
        " VALUES (?, ?, (SELECT COALESCE(MAX(run_seq), 0) + 1 FROM pipeline_runs),"
        " ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            stage,
            batch_id,
            "success" if error is None else "failed",
            counts.input_count,
            counts.output_count,
            counts.new_count,
            duration_ms,
            error,
            started_at,
            now_text(),
        ),
    )
