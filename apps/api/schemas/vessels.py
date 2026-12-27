"""船舶清單與軌跡的回應 Schema。"""

from pydantic import BaseModel


class Vessel(BaseModel):
    mmsi: str
    ship_type: str
    last_raw_id: str
    batch_id: str
    last_event_time: str
    lat: float
    lon: float
    sog: float
    cog: float


class TrackPoint(BaseModel):
    raw_id: str
    event_time: str
    lat: float
    lon: float
    sog: float
    cog: float
    station_id: str
    late_arrival: bool
    clock_offset_ms: int
    is_gap: bool | None
    is_jump: bool | None
    segment_break: bool


class VesselTrack(BaseModel):
    mmsi: str
    points: list[TrackPoint]
