"""管線執行與執行紀錄的 Schema。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from api.pipeline.runner import StageName

BATCH_ID_PATTERN = r"^batch-[0-9a-f]{16}$"
BatchId = Annotated[str, Field(pattern=BATCH_ID_PATTERN)]
# 落地由匯入端點負責，不在可指定的階段內
ProcessingStage = Literal["normalize", "dedupe_validate", "enrich_correlate", "serve"]
RunStatus = Literal["success", "failed"]
BatchStageState = Literal["success", "failed", "stale", "not_run"]


class PipelineRunRequest(BaseModel):
    # 拼錯的欄位（例如 stages）若被忽略，會默默重跑所有階段
    model_config = ConfigDict(extra="forbid")

    batch_id: BatchId
    stage: ProcessingStage | None = None


class StageSummary(BaseModel):
    stage: StageName
    input_count: int
    output_count: int
    new_count: int
    duration_ms: int


class PipelineRunResponse(BaseModel):
    run_id: str
    batch_id: str
    stages: list[StageSummary]
    stale_stages: list[ProcessingStage]


class StageRecord(StageSummary):
    status: RunStatus
    error: str | None
    started_at: str
    finished_at: str


class RunRecord(BaseModel):
    run_id: str
    batch_id: str
    source_name: str | None
    status: RunStatus
    started_at: str
    finished_at: str
    duration_ms: int
    stages: list[StageRecord]


class BatchStage(BaseModel):
    # 序列化時一律輸出預設值，OpenAPI 應將這些欄位標記為必填
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    stage: StageName
    state: BatchStageState
    # 僅 not_run 沒有任何紀錄值
    input_count: int | None = None
    output_count: int | None = None
    new_count: int | None = None
    duration_ms: int | None = None
    finished_at: str | None = None


class BatchItem(BaseModel):
    batch_id: str
    source_name: str
    message_count: int
    landed_at: str
    stages: list[BatchStage]
