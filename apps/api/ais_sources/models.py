"""AIS 資料來源轉接層的核心資料模型與協定。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Protocol, runtime_checkable

from api.pipeline.geo import EARTH_RADIUS_M, METERS_PER_NAUTICAL_MILE

StalenessLevel = Literal["live", "stale", "expired"]
BatchFreshnessStatus = Literal["fresh", "frozen_snapshot", "empty"]

_MIN_LAT = -90.0
_MAX_LAT = 90.0
_MIN_LON = -180.0
_MAX_LON = 180.0
# 避免極點附近 cos(lat) 趨近於 0 導致經度跨距除零或數值溢位
_POLE_COS_EPSILON = 1e-6


def _require_finite_float(value: float, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field_name} must be finite")
    return result


def _validate_lat(value: float, field_name: str) -> float:
    lat = _require_finite_float(value, field_name)
    if not (_MIN_LAT <= lat <= _MAX_LAT):
        raise ValueError(f"{field_name} must be within [{_MIN_LAT}, {_MAX_LAT}]")
    return lat


def _validate_lon(value: float, field_name: str) -> float:
    lon = _require_finite_float(value, field_name)
    if not (_MIN_LON <= lon <= _MAX_LON):
        raise ValueError(f"{field_name} must be within [{_MIN_LON}, {_MAX_LON}]")
    return lon


def ensure_utc(value: datetime) -> datetime:
    """驗證 datetime 具時區資訊並正規化為 UTC，避免 naive 時刻誤算時效。"""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class BBox:
    """地理邊界框；允許 min_lon > max_lon 以表示跨國際換日線區域（拆分交由後續階段）。"""

    min_lat: float
    min_lon: float
    max_lat: float
    max_lon: float

    def __post_init__(self) -> None:
        min_lat = _validate_lat(self.min_lat, "min_lat")
        min_lon = _validate_lon(self.min_lon, "min_lon")
        max_lat = _validate_lat(self.max_lat, "max_lat")
        max_lon = _validate_lon(self.max_lon, "max_lon")
        if min_lat > max_lat:
            raise ValueError("min_lat must be less than or equal to max_lat")
        object.__setattr__(self, "min_lat", min_lat)
        object.__setattr__(self, "min_lon", min_lon)
        object.__setattr__(self, "max_lat", max_lat)
        object.__setattr__(self, "max_lon", max_lon)

    def contains(self, lat: float, lon: float) -> bool:
        """判斷座標是否落於邊界框內，兼容一般與跨換日線範圍。"""
        if (
            isinstance(lat, bool)
            or isinstance(lon, bool)
            or not (math.isfinite(lat) and math.isfinite(lon))
        ):
            return False
        if not (_MIN_LAT <= lat <= _MAX_LAT and _MIN_LON <= lon <= _MAX_LON):
            return False
        if not (self.min_lat <= lat <= self.max_lat):
            return False
        if self.min_lon <= self.max_lon:
            return self.min_lon <= lon <= self.max_lon
        return lon >= self.min_lon or lon <= self.max_lon


@dataclass(frozen=True)
class AreaQuery:
    """區域查詢條件：僅允許 bbox 或 (center_lat, center_lon, radius_nm) 其中一種表示法。"""

    bbox: BBox | None = None
    center_lat: float | None = None
    center_lon: float | None = None
    radius_nm: float | None = None

    def __post_init__(self) -> None:
        has_bbox = self.bbox is not None
        circle_fields = (self.center_lat, self.center_lon, self.radius_nm)
        has_any_circle = any(value is not None for value in circle_fields)
        has_all_circle = all(value is not None for value in circle_fields)

        if has_bbox and has_any_circle:
            raise ValueError("provide either bbox or center/radius, not both")
        if not has_bbox and not has_all_circle:
            raise ValueError(
                "must provide either bbox or all of center_lat, center_lon, radius_nm"
            )
        if has_all_circle:
            assert self.center_lat is not None
            assert self.center_lon is not None
            assert self.radius_nm is not None
            center_lat = _validate_lat(self.center_lat, "center_lat")
            center_lon = _validate_lon(self.center_lon, "center_lon")
            radius_nm = _require_finite_float(self.radius_nm, "radius_nm")
            if radius_nm <= 0.0:
                raise ValueError("radius_nm must be positive")
            object.__setattr__(self, "center_lat", center_lat)
            object.__setattr__(self, "center_lon", center_lon)
            object.__setattr__(self, "radius_nm", radius_nm)

    @classmethod
    def from_bbox(
        cls,
        min_lat: float,
        min_lon: float,
        max_lat: float,
        max_lon: float,
    ) -> AreaQuery:
        return cls(bbox=BBox(min_lat=min_lat, min_lon=min_lon, max_lat=max_lat, max_lon=max_lon))

    @classmethod
    def from_center_radius(
        cls,
        center_lat: float,
        center_lon: float,
        radius_nm: float,
    ) -> AreaQuery:
        return cls(center_lat=center_lat, center_lon=center_lon, radius_nm=radius_nm)

    def to_bbox(self) -> BBox:
        """將查詢區域近似轉換為外接邊界框，並在極區與經度邊界安全收斂。"""
        if self.bbox is not None:
            return self.bbox
        assert self.center_lat is not None
        assert self.center_lon is not None
        assert self.radius_nm is not None

        radius_m = self.radius_nm * METERS_PER_NAUTICAL_MILE
        angular_deg = math.degrees(radius_m / EARTH_RADIUS_M)
        min_lat = max(_MIN_LAT, self.center_lat - angular_deg)
        max_lat = min(_MAX_LAT, self.center_lat + angular_deg)

        cos_lat = abs(math.cos(math.radians(self.center_lat)))
        if min_lat <= _MIN_LAT or max_lat >= _MAX_LAT or cos_lat < _POLE_COS_EPSILON:
            return BBox(min_lat=min_lat, min_lon=_MIN_LON, max_lat=max_lat, max_lon=_MAX_LON)

        lon_delta = angular_deg / cos_lat
        if lon_delta >= 180.0:
            return BBox(min_lat=min_lat, min_lon=_MIN_LON, max_lat=max_lat, max_lon=_MAX_LON)

        min_lon = max(_MIN_LON, self.center_lon - lon_delta)
        max_lon = min(_MAX_LON, self.center_lon + lon_delta)
        return BBox(min_lat=min_lat, min_lon=min_lon, max_lat=max_lat, max_lon=max_lon)


@dataclass(frozen=True)
class AisRecord:
    """標準化 AIS 觀測紀錄；時效判斷只允許使用 position_at，received_at 僅供落地稽核。"""

    mmsi: str
    position_at: datetime
    received_at: datetime
    lat: float
    lon: float
    sog: float | None
    cog: float | None
    ship_type: str | None
    name: str | None
    source: str
    station: str | None

    def __post_init__(self) -> None:
        position_at = ensure_utc(self.position_at)
        received_at = ensure_utc(self.received_at)
        lat = _validate_lat(self.lat, "lat")
        lon = _validate_lon(self.lon, "lon")
        sog = _require_finite_float(self.sog, "sog") if self.sog is not None else None
        cog = _require_finite_float(self.cog, "cog") if self.cog is not None else None
        object.__setattr__(self, "position_at", position_at)
        object.__setattr__(self, "received_at", received_at)
        object.__setattr__(self, "lat", lat)
        object.__setattr__(self, "lon", lon)
        object.__setattr__(self, "sog", sog)
        object.__setattr__(self, "cog", cog)


@dataclass(frozen=True)
class AisBatchMetadata:
    """單次抓取批次的中繼資訊，保留截斷狀態、HTTP 狀態與資料來源歸屬聲明。"""

    truncated: bool
    http_status: int | None
    retry_after_sec: int | None
    attribution: str

    def __post_init__(self) -> None:
        if self.retry_after_sec is not None:
            if isinstance(self.retry_after_sec, bool) or not isinstance(
                self.retry_after_sec, int
            ):
                raise ValueError("retry_after_sec must be a non-negative integer or None")
            if self.retry_after_sec < 0:
                raise ValueError("retry_after_sec must be non-negative")


@dataclass(frozen=True)
class AisBatch:
    """AIS 轉接器回傳的不可變批次。"""

    records: tuple[AisRecord, ...]
    metadata: AisBatchMetadata


@runtime_checkable
class SourceAdapter(Protocol):
    """AIS 資料來源轉接器協定。"""

    @property
    def name(self) -> str: ...

    def fetch(self, area: AreaQuery, *, now: datetime | None = None) -> AisBatch: ...
