"""管線執行與執行紀錄的 Schema。"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from api.pipeline.runner import StageName

BATCH_ID_PATTERN = r"^batch-[0-9a-f]{16}$"
BatchId = Annotated[str, Field(pattern=BATCH_ID_PATTERN)]
# 落地由匯入端點負責，不在可指定的階段內
ProcessingStage = Literal["normalize", "dedupe_validate", "enrich_correlate", "serve"]
RunStatus = Literal["success", "failed"]


class PipelineRunRequest(BaseModel):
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
