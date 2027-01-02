"""總覽指標的回應 Schema。"""

from pydantic import BaseModel, ConfigDict


class StationTotals(BaseModel):
    total: int
    healthy: int


class QualityScore(BaseModel):
    """資料品質分數。

    規格未定義此分數，約定為 valid ÷（valid + quarantined），以 deduped_messages
    中的相異訊息計算（重複上傳不影響分數）；沒有任何訊息時為 null。
    """

    score: float | None
    valid: int
    quarantined: int


class EventCounts(BaseModel):
    """欄位須涵蓋 EventTypeName 的全部型別。"""

    # 序列化時一律輸出預設值，OpenAPI 應將這些欄位標記為必填
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    dark_target: int = 0
    ais_gap: int = 0
    implausible_jump: int = 0
    station_degraded: int = 0


class TrendBucket(BaseModel):
    bucket_start: str
    counts: EventCounts


class DashboardSummary(BaseModel):
    # 序列化時一律輸出預設值，OpenAPI 應將這些欄位標記為必填
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    # 全部數據皆來自合成資料
    synthetic: bool = True
    data_time: str | None
    vessels_total: int
    events_pending: int
    stations: StationTotals
    quality: QualityScore
    event_trend: list[TrendBucket]
