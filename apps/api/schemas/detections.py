"""RF 偵測清單的回應 Schema。"""

from typing import Literal

from pydantic import BaseModel

from api.schemas.common import ConfidenceLevel

CorrelationStatus = Literal["matched", "unmatched"]


class Detection(BaseModel):
    raw_id: str
    detection_id: str
    station_id: str
    event_time: str
    lat: float
    lon: float
    position_uncertainty_m: float
    signal_strength_dbm: float
    freq_mhz: float
    fingerprint_id: str | None
    late_arrival: bool
    clock_offset_ms: int
    correlation_status: CorrelationStatus | None
    mmsi: str | None
    confidence: float | None
    confidence_level: ConfidenceLevel | None
