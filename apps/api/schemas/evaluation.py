"""評估報告的回應 Schema，以及評分所需的對帳檔欄位。"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel

from api.pipeline.events import EventType


class EvaluationThresholds(BaseModel):
    min_precision: float
    min_recall: float
    gap_min_iou: float


class EventScore(BaseModel):
    event_type: EventType
    tp: int
    fp: int
    fn: int
    precision: float | None
    recall: float | None
    passed: bool


class EvaluationReport(BaseModel):
    synthetic: bool
    batch_id: str
    status: Literal["available", "no_ground_truth"]
    seed: int | None
    thresholds: EvaluationThresholds
    scores: list[EventScore]
    dark_targets_injected: int | None
    dark_targets_found: int | None
    untraceable_events: int | None
    unreadable_files: list[str]


def _check_iso_time(text: str) -> str:
    # 以評分實際使用的解析器檢查；pydantic 的 datetime 接受的格式較寬
    datetime.fromisoformat(text)
    return text


_IsoTime = Annotated[str, AfterValidator(_check_iso_time)]


class _DarkTarget(BaseModel):
    rf_event_ids: list[str]


class _AisGap(BaseModel):
    mmsi: str
    last_ais_before: _IsoTime
    first_ais_after: _IsoTime


class _ImplausibleJump(BaseModel):
    content_hash: str
    mmsi: str


class _Injections(BaseModel):
    dark_target: list[_DarkTarget]
    ais_gap: list[_AisGap]
    implausible_jump: list[_ImplausibleJump]


class EvaluationGroundTruth(BaseModel):
    """評分前先驗證結構，才不必靠攔截 KeyError 判斷而把程式錯誤也歸咎於對帳檔。"""

    seed: int
    injections: _Injections
