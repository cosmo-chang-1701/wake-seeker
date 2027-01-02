"""各端點共用的 Schema 型別。"""

from typing import Literal

from pydantic import BaseModel

EventTypeName = Literal["dark_target", "ais_gap", "implausible_jump", "station_degraded"]
EventStatus = Literal["pending", "confirmed", "false_positive", "monitoring"]
ConfidenceLevel = Literal["high", "medium", "low"]
SourceName = Literal["ais", "rf", "heartbeat"]


class ItemList[T](BaseModel):
    items: list[T]
    total: int
