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
            ("normalize", partial(normalize_batch, database, batch.batch_id, config)),
            (
                "dedupe_validate",
                partial(dedupe_and_validate_batch, database, batch.batch_id, config),
            ),
            (
                "enrich_correlate",
                partial(enrich_correlate_batch, database, batch.batch_id, config),
            ),
            ("serve", partial(serve_batch, database, batch.batch_id, config)),
        ],
    )


def run_landing(database: Database, batch: RawBatch) -> PipelineRunResult:
    return _run(database, batch.batch_id, [("landing", partial(land_batch, database, batch))])


def run_single_stage(
    database: Database,
    stage: Literal["normalize", "dedupe_validate", "enrich_correlate", "serve"],
    batch_id: str,
    config: PipelineConfig,
) -> PipelineRunResult:
    functions = {
        "normalize": normalize_batch,
        "dedupe_validate": dedupe_and_validate_batch,
        "enrich_correlate": enrich_correlate_batch,
        "serve": serve_batch,
    }
    if stage not in functions:
        raise ValueError(f"不支援單獨執行的階段：{stage}")
    return _run(database, batch_id, [(stage, partial(functions[stage], database, batch_id, config))])


def _run(database: Database, batch_id: str, stages: list[_Stage]) -> PipelineRunResult:
    run_id = str(uuid.uuid4())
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
        # 各階段函式自身即為單一交易，失敗時已回滾
        counts = call()
    except Exception as error:
        message = f"{type(error).__name__}: {error}".replace("\x00", "")
        try:
            _record(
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
    duration_ms = elapsed_ms()
    _record(database, (run_id, stage), batch_id, counts, (duration_ms, started_at), None)
    return StageResult(stage=stage, counts=counts, duration_ms=duration_ms)


def _record(
    database: Database,
    key: tuple[str, StageName],
    batch_id: str,
    counts: StageCounts,
    timing: tuple[int, str],
    error: str | None,
) -> None:
    run_id, stage = key
    duration_ms, started_at = timing
    with database.transaction():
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
