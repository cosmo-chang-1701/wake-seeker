"""已落地批次與各階段最新狀態查詢。"""

from typing import Any, get_args

from api.db import Database
from api.pipeline.runner import StageName
from api.schemas.common import ItemList
from api.schemas.pipeline import BatchItem, BatchStage, BatchStageState

_STAGES: tuple[StageName, ...] = get_args(StageName)


def list_batches(database: Database, *, limit: int, offset: int) -> ItemList[BatchItem]:
    # 總數、分頁與階段狀態須出自同一份資料狀態
    with database.snapshot():
        total = database.fetch_all("SELECT COUNT(*) AS total FROM ingest_batches")[0]["total"]
        page = database.fetch_all(
            "SELECT batch_id, source_name, message_count, landed_at FROM ingest_batches"
            " ORDER BY landed_at DESC, batch_id LIMIT ? OFFSET ?",
            (limit, offset),
        )
        latest = _latest_runs(database, [row["batch_id"] for row in page])
    items = [
        BatchItem(**row, stages=_to_stages(latest.get(row["batch_id"], {}))) for row in page
    ]
    return ItemList[BatchItem](items=items, total=total)


def _latest_runs(
    database: Database, batch_ids: list[str]
) -> dict[str, dict[str, dict[str, Any]]]:
    """整頁批次的各階段最新紀錄一次查回，依批次與階段分組。"""
    if not batch_ids:
        return {}
    placeholders = ", ".join("?" for _ in batch_ids)
    # 重跑歷史會持續累積，只取各階段 run_seq 最大的一筆
    rows = database.fetch_all(
        "SELECT batch_id, stage, run_seq, status, input_count, output_count, new_count,"
        " duration_ms, finished_at FROM pipeline_runs WHERE run_seq IN"
        " (SELECT MAX(run_seq) FROM pipeline_runs"
        f" WHERE batch_id IN ({placeholders}) GROUP BY batch_id, stage)",
        batch_ids,
    )
    latest: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        latest.setdefault(row["batch_id"], {})[row["stage"]] = row
    return latest


def _to_stages(runs: dict[str, dict[str, Any]]) -> list[BatchStage]:
    stages: list[BatchStage] = []
    # 過期判定須與 require_stages_current 一致：landing 只增不改，不列入比較
    upstream_seq = 0
    for stage in _STAGES:
        run = runs.get(stage)
        if run is None:
            stages.append(BatchStage(stage=stage, state="not_run"))
            continue
        state: BatchStageState = "success"
        if run["status"] == "failed":
            state = "failed"
        elif stage != "landing" and upstream_seq > run["run_seq"]:
            state = "stale"
        if stage != "landing":
            upstream_seq = max(upstream_seq, run["run_seq"])
        # 多出的 run_seq 等欄位由 Pydantic 忽略
        stages.append(BatchStage.model_validate({**run, "state": state}))
    return stages
