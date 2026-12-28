"""評估報告的回應 Schema，以及評分所需的對帳檔欄位。"""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, field_validator, model_validator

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


def _check_order(start: str, end: str) -> None:
    # 起訖顛倒或等長的區間與任何事件的重疊皆為 0，照常評分會誤記為偵測失敗
    # 以 timestamp 比較：有無時區的字串混用時，datetime 直接比較會拋出 TypeError
    if datetime.fromisoformat(start).timestamp() >= datetime.fromisoformat(end).timestamp():
        raise ValueError("起始時間必須早於結束時間")


class _DarkTarget(BaseModel):
    rf_event_ids: list[str]


class _AisGap(BaseModel):
    mmsi: str
    last_ais_before: _IsoTime
    first_ais_after: _IsoTime

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        _check_order(self.last_ais_before, self.first_ais_after)
        return self


class _ImplausibleJump(BaseModel):
    content_hash: str
    mmsi: str


class _StationOutage(BaseModel):
    station_id: str
    start: _IsoTime
    end: _IsoTime

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        _check_order(self.start, self.end)
        return self


class _Injections(BaseModel):
    dark_target: list[_DarkTarget]
    ais_gap: list[_AisGap]
    implausible_jump: list[_ImplausibleJump]
    # 舊版對帳檔沒有此鍵；model_dump(exclude_unset=True) 可保留「缺鍵」與「有鍵」的差別
    station_degraded: list[_StationOutage] | None = None

    @field_validator("station_degraded")
    @classmethod
    def _reject_null(cls, value: list[_StationOutage] | None) -> list[_StationOutage]:
        # 預設值不經此檢查：走到這裡代表檔案明寫了 null，屬於格式錯誤而非舊版檔案
        if value is None:
            raise ValueError("station_degraded 不可為 null")
        return value


class EvaluationGroundTruth(BaseModel):
    """評分前先驗證結構，才不必靠攔截 KeyError 判斷而把程式錯誤也歸咎於對帳檔。"""

    seed: int
    injections: _Injections
