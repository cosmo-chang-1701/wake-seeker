"""船舶運動：直線航行，碰到海域邊界即折返。

位置為時間的解析函數，任一時刻都可直接求值且保持連續。
"""

import math
import random
from dataclasses import dataclass

from simulator import settings
from simulator.geo import NM_PER_DEG_LAT


@dataclass(frozen=True)
class Vessel:
    mmsi: str
    ship_type: str
    fingerprint_id: str
    speed_knots: float
    lat0: float
    lon0: float
    lat_rate: float  # 度／秒
    lon_rate: float  # 度／秒
    ais_phase_s: int
    freq_mhz: float


@dataclass(frozen=True)
class State:
    lat: float
    lon: float
    cog: float


def _fold(value: float, low: float, high: float) -> tuple[float, int]:
    """將無界座標折回區間，同時回傳目前行進方向。"""
    span = high - low
    phase = (value - low) % (2 * span)
    if phase <= span:
        return low + phase, 1
    return low + 2 * span - phase, -1


def state_at(vessel: Vessel, time_s: int) -> State:
    lat, lat_dir = _fold(
        vessel.lat0 + vessel.lat_rate * time_s, *settings.VESSEL_LAT_RANGE
    )
    lon, lon_dir = _fold(
        vessel.lon0 + vessel.lon_rate * time_s, *settings.VESSEL_LON_RANGE
    )
    north = vessel.lat_rate * lat_dir
    east = vessel.lon_rate * lon_dir * math.cos(math.radians(lat))
    return State(lat, lon, math.degrees(math.atan2(east, north)) % 360.0)


def turns_between(vessel: Vessel, start_s: int, end_s: int) -> bool:
    """判斷兩時刻之間是否曾在邊界折返。"""
    axes = (
        (vessel.lat0, vessel.lat_rate, settings.VESSEL_LAT_RANGE),
        (vessel.lon0, vessel.lon_rate, settings.VESSEL_LON_RANGE),
    )
    for origin, rate, (low, high) in axes:
        first = math.floor((origin + rate * start_s - low) / (high - low))
        last = math.floor((origin + rate * end_s - low) / (high - low))
        if first != last:
            return True
    return False


def create_vessels(rng: random.Random, fingerprints: list[str]) -> list[Vessel]:
    mid_lat = sum(settings.VESSEL_LAT_RANGE) / 2
    vessels: list[Vessel] = []
    for number, fingerprint_id in enumerate(fingerprints, start=1):
        ship_type, slowest, fastest = settings.SHIP_SPEED_KNOTS[
            (number - 1) % len(settings.SHIP_SPEED_KNOTS)
        ]
        speed = round(rng.uniform(slowest, fastest), 1)
        heading = rng.uniform(0.0, 2 * math.pi)
        degrees_per_s = speed / 3600 / NM_PER_DEG_LAT
        vessels.append(
            Vessel(
                mmsi=str(settings.MMSI_BASE + number),
                ship_type=ship_type,
                fingerprint_id=fingerprint_id,
                speed_knots=speed,
                lat0=rng.uniform(*settings.VESSEL_LAT_RANGE),
                lon0=rng.uniform(*settings.VESSEL_LON_RANGE),
                lat_rate=degrees_per_s * math.cos(heading),
                lon_rate=degrees_per_s
                * math.sin(heading)
                / math.cos(math.radians(mid_lat)),
                ais_phase_s=rng.randrange(settings.AIS_INTERVAL_S),
                freq_mhz=rng.uniform(*settings.RF_FREQ_RANGE_MHZ),
            )
        )
    return vessels
