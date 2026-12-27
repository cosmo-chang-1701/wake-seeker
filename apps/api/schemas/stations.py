"""感測站狀態的回應 Schema。"""

from typing import Literal

from pydantic import BaseModel

from api.schemas.common import ItemList

StationHealth = Literal["healthy", "degraded", "offline"]
ReportedStatus = Literal["online", "degraded", "offline"]


class StationItem(BaseModel):
    station_id: str
    health: StationHealth
    reported_status: ReportedStatus
    is_stale: bool
    last_heartbeat_at: str
    reported_clock_offset_ms: int
    buffered_records: int
    heartbeat_count: int


class StationList(ItemList[StationItem]):
    # 逾時判斷的基準：所有站點中最新的心跳時間
    reference_time: str | None
