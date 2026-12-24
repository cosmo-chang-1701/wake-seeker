"""合成場景使用的簡易地理換算。"""

import math

from simulator import settings

# 1 緯度分約等於 1 海里
NM_PER_DEG_LAT = 60.0
# 經驗值：以緯度 1 度約 111,200 公尺換算，小範圍內誤差可忽略
METERS_PER_DEG_LAT = 111_200.0


def nearest_station(lat: float, lon: float) -> str:
    """回傳距真實位置最近的感測站。"""
    scale = math.cos(math.radians(lat))
    return min(
        settings.STATIONS,
        key=lambda s: (s[1] - lat) ** 2 + ((s[2] - lon) * scale) ** 2,
    )[0]


def offset_position(
    lat: float, lon: float, north_m: float, east_m: float
) -> tuple[float, float]:
    """以公尺為單位平移座標。"""
    new_lat = lat + north_m / METERS_PER_DEG_LAT
    new_lon = lon + east_m / (METERS_PER_DEG_LAT * math.cos(math.radians(lat)))
    return new_lat, new_lon
