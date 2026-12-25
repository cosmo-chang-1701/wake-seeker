"""訊息草稿與正常（未注入格式類異常前）的訊息產生。"""

import math
import random
from dataclasses import dataclass, field

from simulator import settings
from simulator.geo import nearest_station, offset_position
from simulator.motion import State, Vessel, state_at

PayloadValue = str | int | float | None


@dataclass
class Message:
    """一則訊息及注入程式留下的標籤；標籤是 ground truth 的唯一來源。"""

    source: str
    station_id: str
    true_s: int
    # 鍵的順序即輸出順序；timestamp 於套用時鐘偏移時才填入
    payload: dict[str, PayloadValue]
    emitter: str = ""
    latency_ms: int = 0
    copy_delays_ms: list[int] = field(default_factory=list)
    late: bool = False
    missing_value: bool = False
    time_corrected: bool = False
    format_normalized: bool = False
    text: str = ""

    @property
    def received_ms(self) -> int:
        """首次接收時間，以距期間起點的毫秒表示。"""
        return self.true_s * 1000 + self.latency_ms


def make_ais(vessel: Vessel, time_s: int, lat: float, lon: float, state: State) -> Message:
    """station_id 依真實位置決定，即使回報座標已跳變。"""
    station_id = nearest_station(state.lat, state.lon)
    return Message(
        source="ais",
        station_id=station_id,
        true_s=time_s,
        emitter=vessel.mmsi,
        payload={
            "mmsi": vessel.mmsi,
            "timestamp": None,
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "sog": round(vessel.speed_knots, 1),
            # 先取一位小數再取餘數，避免進位後出現 360.0
            "cog": round(round(state.cog, 1) % 360.0, 1),
            "ship_type": vessel.ship_type,
            "station_id": station_id,
        },
    )


def make_rf(
    rng: random.Random,
    emitter: str,
    time_s: int,
    lat: float,
    lon: float,
    freq_mhz: float,
    fingerprint_id: str,
    signal_range: tuple[float, float],
) -> Message:
    station_id = nearest_station(lat, lon)
    uncertainty = rng.randint(*settings.RF_UNCERTAINTY_RANGE_M)
    # 取平方根使估計點在圓面上均勻分布
    radius = uncertainty * settings.RF_ERROR_FRACTION * math.sqrt(rng.random())
    bearing = rng.uniform(0.0, 2 * math.pi)
    est_lat, est_lon = offset_position(
        lat, lon, radius * math.cos(bearing), radius * math.sin(bearing)
    )
    jitter = settings.RF_FREQ_JITTER_MHZ
    fingerprint: str | None = fingerprint_id
    if rng.random() < settings.RF_NULL_FINGERPRINT_RATE:
        fingerprint = None
    return Message(
        source="rf",
        station_id=station_id,
        true_s=time_s,
        emitter=emitter,
        payload={
            "event_id": None,
            "timestamp": None,
            "station_id": station_id,
            "freq_mhz": round(freq_mhz + rng.uniform(-jitter, jitter), 3),
            "signal_strength_dbm": round(rng.uniform(*signal_range), 1),
            "estimated_lat": round(est_lat, 5),
            "estimated_lon": round(est_lon, 5),
            "position_uncertainty_m": uncertainty,
            "fingerprint_id": fingerprint,
        },
    )


def make_vessel_rf(rng: random.Random, vessel: Vessel, time_s: int) -> Message:
    state = state_at(vessel, time_s)
    return make_rf(
        rng,
        vessel.mmsi,
        time_s,
        state.lat,
        state.lon,
        vessel.freq_mhz,
        vessel.fingerprint_id,
        settings.RF_SIGNAL_RANGE_DBM,
    )


def generate_vessel_rf(rng: random.Random, vessels: list[Vessel]) -> list[Message]:
    detections: list[Message] = []
    for vessel in vessels:
        time_s = rng.randint(0, settings.RF_INTERVAL_RANGE_S[1] - settings.RF_INTERVAL_RANGE_S[0])
        while time_s < settings.PERIOD_SECONDS:
            detections.append(make_vessel_rf(rng, vessel, time_s))
            time_s += rng.randint(*settings.RF_INTERVAL_RANGE_S)
    return detections


def assign_event_ids(detections: list[Message]) -> None:
    """依真實時間統一編號；同秒以估計位置排序，避免編號洩漏哪些偵測屬於注入。"""
    ordered = sorted(
        detections,
        key=lambda m: (
            m.true_s,
            m.payload["estimated_lat"],
            m.payload["estimated_lon"],
        ),
    )
    for number, message in enumerate(ordered, start=1):
        message.payload["event_id"] = f"RF-{number:06d}"


def make_heartbeat(station_id: str, time_s: int, status: str, buffered: int) -> Message:
    return Message(
        source="heartbeat",
        station_id=station_id,
        true_s=time_s,
        payload={
            "station_id": station_id,
            "timestamp": None,
            "status": status,
            "clock_offset_ms": 0,
            "buffered_records": buffered,
        },
    )
