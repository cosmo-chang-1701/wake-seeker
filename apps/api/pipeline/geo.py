"""球面幾何小工具：僅用於衍生特徵與關聯，任何通過驗證的座標都不得拋出例外。"""

import math
from collections.abc import Sequence
from itertools import pairwise

EARTH_RADIUS_M = 6_371_000.0
METERS_PER_NAUTICAL_MILE = 1852.0


def _wrap_degrees(degrees: float) -> float:
    """將經度（差）收斂到 [-180, 180)，跨換日線時才不會繞地球一圈。"""
    return (degrees + 180.0) % 360.0 - 180.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    half_dphi = (phi2 - phi1) / 2
    half_dlambda = math.radians(lon2 - lon1) / 2
    a = math.sin(half_dphi) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(half_dlambda) ** 2
    # 浮點誤差可能讓 a 略超出 [0, 1]（對蹠點）
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1.0, max(0.0, a))))


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """由第一點出發的起始方位角，[0, 360)。"""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)
    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda)
    return math.degrees(math.atan2(y, x)) % 360.0


def dead_reckon(lat: float, lon: float, course_deg: float, distance_m: float) -> tuple[float, float]:
    """沿大圓依起始航向推算位置；距離為負代表往回推。"""
    delta = distance_m / EARTH_RADIUS_M
    theta = math.radians(course_deg)
    phi1 = math.radians(lat)
    sin_phi2 = math.sin(phi1) * math.cos(delta) + math.cos(phi1) * math.sin(delta) * math.cos(theta)
    sin_phi2 = min(1.0, max(-1.0, sin_phi2))
    y = math.sin(theta) * math.sin(delta) * math.cos(phi1)
    x = math.cos(delta) - math.sin(phi1) * sin_phi2
    return math.degrees(math.asin(sin_phi2)), _wrap_degrees(lon + math.degrees(math.atan2(y, x)))


def distance_to_polyline_m(lat: float, lon: float, line: Sequence[tuple[float, float]]) -> float:
    """以查詢點為原點做局部平面投影；參考線與船舶僅相距數十公里，誤差可忽略。"""
    scale = math.cos(math.radians(lat))

    def project(point: tuple[float, float]) -> tuple[float, float]:
        x = math.radians(_wrap_degrees(point[1] - lon)) * scale * EARTH_RADIUS_M
        return x, math.radians(point[0] - lat) * EARTH_RADIUS_M

    points = [project(point) for point in line]
    if len(points) == 1:
        return math.hypot(*points[0])
    return min(_origin_to_segment(start, end) for start, end in pairwise(points))


def _origin_to_segment(start: tuple[float, float], end: tuple[float, float]) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length_squared = dx * dx + dy * dy
    along = 0.0
    if length_squared > 0:
        along = min(1.0, max(0.0, -(start[0] * dx + start[1] * dy) / length_squared))
    return math.hypot(start[0] + along * dx, start[1] + along * dy)
