"""事件清單、事件明細與人工處置的 Schema。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from api.pipeline.messages import is_storable_text
from api.schemas.common import ConfidenceLevel, EventStatus, EventTypeName, ItemList

DispositionStatus = Literal["confirmed", "false_positive", "monitoring"]
OperatorRole = Literal["duty_operator", "data_engineer", "system_admin"]
DarkTargetLabel = Literal["known_vessel", "unknown_target", "noise"]
TrackSide = Literal["before", "after"]

NOTE_MAX_LENGTH = 1000


class EventSummary(BaseModel):
    event_id: str
    batch_id: str
    event_type: EventTypeName
    status: EventStatus
    mmsi: str | None
    station_id: str | None
    started_at: str
    ended_at: str
    lat: float | None
    lon: float | None
    position_uncertainty_m: float | None
    confidence: float | None
    detected_at: str
    is_current: bool


class DarkTargetDetails(BaseModel):
    kind: Literal["dark_target"]
    signal_strength_dbm: float
    threshold_dbm: float
    gate_m: float
    candidate_count: int
    label: DarkTargetLabel
    probabilities: dict[DarkTargetLabel, float]
    model_name: str
    model_version: str


class GapEvidence(BaseModel):
    raw_id: str
    detection_id: str
    basis: Literal["fingerprint", "nearby"]


class AisGapDetails(BaseModel):
    kind: Literal["ais_gap"]
    duration_s: float
    threshold_s: float
    evidence: list[GapEvidence]
    # 佐證總筆數；大於 evidence 長度時，僅回傳前段，其餘由佐證分頁端點讀取
    evidence_total: int


class ImplausibleJumpDetails(BaseModel):
    # 序列化時一律輸出預設值，OpenAPI 應將這些欄位標記為必填
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    kind: Literal["implausible_jump"]
    implied_speed_kn: float | None
    speed_limit_kn: float
    distance_m: float
    elapsed_s: float
    # 一般跳變，以及此欄位新增前就已儲存的事件為 null；
    # 處置證據快照刻意不收此欄位，快照格式因此維持不變；代價是同時刻跳變的處置快照
    # 只存有 speed_limit_kn，沒有實際決定判定的距離門檻
    same_time_tolerance_m: float | None = None


class StationDegradedDetails(BaseModel):
    """duration_s 自本批次的 anchor 起算；心跳筆數與 max_buffered_records 涵蓋整段期間。"""

    kind: Literal["station_degraded"]
    duration_s: float
    abnormal_heartbeats: int
    offline_heartbeats: int
    min_heartbeats: int
    max_buffered_records: int
    recovered: bool


EventDetails = Annotated[
    DarkTargetDetails | AisGapDetails | ImplausibleJumpDetails | StationDegradedDetails,
    Field(discriminator="kind"),
]


class TrackFragmentPoint(BaseModel):
    raw_id: str
    event_time: str
    lat: float
    lon: float
    sog: float
    cog: float
    side: TrackSide


class ScoreComponent(BaseModel):
    name: Literal["spatial", "temporal", "fingerprint", "course"]
    value: float
    weight: float


class RecordTrace(BaseModel):
    """回溯到 raw_messages 原文的關聯紀錄；後兩欄為儲存的原文，不重新序列化。"""

    raw_id: str
    batch_id: str
    source: Literal["ais", "rf", "heartbeat"]
    content_hash: str
    received_at: str
    reported_time: str | None
    event_time: str | None
    clock_offset_ms: int
    late_arrival: bool
    station_id: str | None
    lat: float | None
    lon: float | None
    position_uncertainty_m: float | None
    normalized_json: str
    raw_payload: str


class CorrelationEvidence(BaseModel):
    correlation_id: str
    role: Literal["subject", "evidence"]
    kind: Literal["rf_ais", "ais_track", "station_heartbeat"]
    status: Literal["matched", "unmatched"]
    mmsi: str | None
    candidate_count: int
    time_delta_ms: int | None
    distance_m: float | None
    gate_m: float | None
    confidence: float | None
    confidence_level: ConfidenceLevel | None
    components: list[ScoreComponent]
    fingerprint_mmsi: str | None
    fingerprint_support: int
    fingerprint_share: float | None
    is_current: bool
    anchor: RecordTrace
    matched: RecordTrace | None


class DispositionRecord(BaseModel):
    disposition_id: str
    event_id: str
    previous_status: EventStatus
    new_status: DispositionStatus
    operator_role: OperatorRole
    note: str
    disposed_at: str
    # 處置當下的事件證據；null 表示紀錄早於證據快照功能，或本回應未附上（見下一欄）
    evidence_json: str | None
    # true 表示快照仍保存在稽核紀錄中，只是明細回應僅附最新幾筆處置的快照；可由單筆處置端點讀取
    evidence_json_omitted: bool
    # 讀取時與現行證據比對而得；沒有快照或快照格式版本無法辨識時為 null
    evidence_changed: bool | None


# evidence_changed 與 evidence_json_omitted 於讀取時決定，稽核表沒有這兩欄
DISPOSITION_COLUMNS = tuple(
    name
    for name in DispositionRecord.model_fields
    if name not in ("evidence_changed", "evidence_json_omitted")
)


class VersionedItemList[T](ItemList[T]):
    """事件明細的分頁回應；data_version 與明細的不同，代表兩次讀取之間執行過管線。"""

    data_version: int


class EventDetail(EventSummary):
    details: EventDetails
    track_fragment: list[TrackFragmentPoint]
    correlations: list[CorrelationEvidence]
    # 事件的關聯紀錄總筆數；大於 correlations 長度時，僅回傳事件主體與最早的部分，
    # 其餘由關聯紀錄分頁端點讀取
    correlations_total: int
    dispositions: list[DispositionRecord]
    # 讀取時最近一次成功管線階段的序號；重跑常沿用相同的編號與總數，呼叫端需靠它分辨資料版本
    data_version: int


class DispositionRequest(BaseModel):
    # 拼錯或多送的欄位若默默忽略，呼叫端會以為內容已寫入稽核紀錄
    model_config = ConfigDict(extra="forbid")

    status: DispositionStatus
    expected_status: EventStatus
    operator_role: OperatorRole
    note: str = Field(default="", max_length=NOTE_MAX_LENGTH)

    @field_validator("note")
    @classmethod
    def _require_storable(cls, value: str) -> str:
        if not is_storable_text(value):
            raise ValueError("note 不得含 NUL 或落單 surrogate")
        return value


class DispositionResult(BaseModel):
    event: EventSummary
    disposition: DispositionRecord
