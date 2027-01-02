"""管線執行、執行紀錄與批次清單端點。"""

import logging
import re
from typing import Annotated, Any, get_args

from fastapi import APIRouter, Depends, Query

from api.batch_queries import list_batches
from api.db import Database, is_database_busy
from api.dependencies import get_database, get_pipeline_config
from api.errors import ApiError, error_responses
from api.pipeline.config import PipelineConfig
from api.pipeline.queries import StagePrerequisiteError, require_landed_batch
from api.pipeline.runner import (
    PipelineBusyError,
    PipelineRunResult,
    rerun_batch,
    run_single_stage,
)
from api.schemas.common import ItemList
from api.schemas.pipeline import (
    BATCH_ID_PATTERN,
    BatchItem,
    PipelineRunRequest,
    PipelineRunResponse,
    ProcessingStage,
    RunRecord,
    StageRecord,
    StageSummary,
)

router = APIRouter()

_logger = logging.getLogger(__name__)
_STAGE_ORDER: tuple[ProcessingStage, ...] = get_args(ProcessingStage)
# 超過資料庫整數範圍的 offset 會變成寫入錯誤而非參數錯誤
_MAX_OFFSET = 2**63 - 1
# 僅這些例外的訊息由本專案撰寫；其他例外訊息可能含主機名稱或資料列內容
_PUBLIC_ERROR_TYPES = frozenset({StagePrerequisiteError.__name__, LookupError.__name__})
_STORED_ERROR = re.compile(r"(?P<type_name>[A-Za-z_]\w*): (?P<message>.*)", re.DOTALL)


@router.post(
    "/pipeline/run",
    responses=error_responses(
        "host_not_allowed",
        "batch_not_found",
        "pipeline_busy",
        "stage_prerequisite",
        "invalid_request",
        "pipeline_failed",
        "internal_error",
        "database_unavailable",
    ),
)
def run_stages(
    request: PipelineRunRequest,
    database: Annotated[Database, Depends(get_database, scope="function")],
    config: Annotated[PipelineConfig, Depends(get_pipeline_config)],
) -> PipelineRunResponse:
    # 批次語句可能超過一般請求的期限；鎖等待期限維持不變
    database.set_timeouts(statement_s=0)
    # 須在執行前檢查：交給各階段檢查的話，會替不存在的批次留下失敗紀錄
    try:
        require_landed_batch(database, request.batch_id)
    except LookupError as error:
        raise ApiError(404, "batch_not_found", str(error)) from None
    run = _execute(database, request, config)
    stale = () if request.stage is None else _STAGE_ORDER[_STAGE_ORDER.index(request.stage) + 1 :]
    return PipelineRunResponse(
        run_id=run.run_id,
        batch_id=run.batch_id,
        stages=[
            StageSummary(
                stage=result.stage,
                input_count=result.counts.input_count,
                output_count=result.counts.output_count,
                new_count=result.counts.new_count,
                duration_ms=result.duration_ms,
            )
            for result in run.stages
        ],
        stale_stages=list(stale),
    )


def _execute(
    database: Database, request: PipelineRunRequest, config: PipelineConfig
) -> PipelineRunResult:
    previous_seq = _latest_run_seq(database, request.batch_id)
    try:
        if request.stage is None:
            return rerun_batch(database, request.batch_id, config)
        return run_single_stage(database, request.stage, request.batch_id, config)
    except PipelineBusyError as error:
        raise ApiError(409, "pipeline_busy", str(error)) from None
    except StagePrerequisiteError as error:
        raise ApiError(409, "stage_prerequisite", _without_report_hint(str(error))) from None
    except Exception as error:
        # 鎖等待逾時可重試，交給統一錯誤處理回應 503
        if is_database_busy(error):
            raise
        _logger.exception("批次 %s 的管線執行失敗", request.batch_id)
        stage = request.stage or _failed_stage(database, request.batch_id, previous_seq)
        where = "" if stage is None else f" {stage} 階段"
        raise ApiError(
            500,
            "pipeline_failed",
            f"批次 {request.batch_id} 的管線{where}執行失敗，詳情請查看管線執行紀錄",
        ) from None


def _without_report_hint(message: str) -> str:
    # 前置條件訊息與品質報告共用；執行管線的呼叫端並未要求報告
    return message.removesuffix("，無法產生品質報告").replace("後再產生品質報告", "後再繼續")


def _latest_run_seq(database: Database, batch_id: str) -> int:
    rows = database.fetch_all(
        "SELECT COALESCE(MAX(run_seq), 0) AS latest_seq FROM pipeline_runs WHERE batch_id = ?",
        (batch_id,),
    )
    return int(rows[0]["latest_seq"])


def _failed_stage(database: Database, batch_id: str, after_seq: int) -> str | None:
    """完整執行的例外不帶階段名稱，改由本次新增的失敗紀錄得知。"""
    try:
        rows = database.fetch_all(
            "SELECT stage FROM pipeline_runs"
            " WHERE batch_id = ? AND run_seq > ? AND status = 'failed'"
            " ORDER BY run_seq DESC LIMIT 1",
            (batch_id, after_seq),
        )
    except Exception:
        # 可能正是資料庫中斷造成失敗；查不到階段不應蓋掉原本要回報的錯誤
        _logger.exception("無法查詢批次 %s 失敗的階段", batch_id)
        return None
    return str(rows[0]["stage"]) if rows else None


@router.get(
    "/pipeline/runs",
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def list_runs(
    database: Annotated[Database, Depends(get_database, scope="function")],
    batch_id: Annotated[str | None, Query(pattern=BATCH_ID_PATTERN)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    offset: Annotated[int, Query(ge=0, le=_MAX_OFFSET)] = 0,
) -> ItemList[RunRecord]:
    where = "" if batch_id is None else " WHERE batch_id = ?"
    params: tuple[str, ...] = () if batch_id is None else (batch_id,)
    with database.snapshot():
        total = database.fetch_all(
            "SELECT COUNT(DISTINCT run_id) AS total FROM pipeline_runs" + where, params
        )[0]["total"]
        page = database.fetch_all(
            "SELECT run_id, MAX(run_seq) AS latest_seq FROM pipeline_runs"
            + where
            + " GROUP BY run_id ORDER BY latest_seq DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        )
        run_ids = [row["run_id"] for row in page]
        stages = _load_stages(database, run_ids)
    return ItemList[RunRecord](
        items=[_to_record(stages[run_id]) for run_id in run_ids], total=total
    )


def _load_stages(database: Database, run_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not run_ids:
        return {}
    placeholders = ", ".join("?" for _ in run_ids)
    rows = database.fetch_all(
        "SELECT p.run_id, p.stage, p.batch_id, b.source_name, p.status, p.input_count,"
        " p.output_count, p.new_count, p.duration_ms, p.error, p.started_at, p.finished_at"
        " FROM pipeline_runs p LEFT JOIN ingest_batches b ON b.batch_id = p.batch_id"
        f" WHERE p.run_id IN ({placeholders}) ORDER BY p.run_seq",
        run_ids,
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(row["run_id"], []).append(row)
    return grouped


def _public_error(stored: str | None) -> str | None:
    """資料庫保留原文供除錯，對外僅回傳可公開的內容。"""
    if stored is None:
        return None
    parsed = _STORED_ERROR.fullmatch(stored)
    if parsed is not None and parsed["type_name"] in _PUBLIC_ERROR_TYPES:
        return _without_report_hint(parsed["message"])
    type_name = "" if parsed is None else f"（{parsed['type_name']}）"
    return f"執行失敗{type_name}，詳情請查看伺服器日誌"


def _to_record(rows: list[dict[str, Any]]) -> RunRecord:
    """rows 為同一次執行的各階段，依執行順序排列。"""
    # 多出的 run_id 等欄位由 Pydantic 忽略
    stages = [
        StageRecord.model_validate({**row, "error": _public_error(row["error"])}) for row in rows
    ]
    return RunRecord(
        run_id=rows[0]["run_id"],
        batch_id=rows[0]["batch_id"],
        source_name=rows[0]["source_name"],
        status="failed" if any(stage.status == "failed" for stage in stages) else "success",
        started_at=stages[0].started_at,
        finished_at=stages[-1].finished_at,
        duration_ms=sum(stage.duration_ms for stage in stages),
        stages=stages,
    )


@router.get(
    "/batches",
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def get_batches(
    database: Annotated[Database, Depends(get_database, scope="function")],
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    offset: Annotated[int, Query(ge=0, le=_MAX_OFFSET)] = 0,
) -> ItemList[BatchItem]:
    return list_batches(database, limit=limit, offset=offset)
