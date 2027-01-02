"""全球 10°×10° 覆蓋網格、跨國際換日線邊界框拆分與 AIS 紀錄去重。"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from api.ais_sources.models import AisRecord, BBox

DEFAULT_GRID_STEP_DEG = 10.0

_MIN_LAT = -90.0
_MAX_LAT = 90.0
_MIN_LON = -180.0
_MAX_LON = 180.0
_LAT_SPAN = _MAX_LAT - _MIN_LAT
_LON_SPAN = _MAX_LON - _MIN_LON
# 驗證網格步長可整除經緯度全距的容許誤差（避免十進位浮點表示誤差）
_DIVISOR_TOLERANCE = 1e-9
# 邊界框上界落於格線時不溢入鄰格的容許誤差
_BOUNDARY_TOLERANCE = 1e-12


def _require_finite_float(value: float, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field_name} must be finite")
    return result


@dataclass(frozen=True)
class GridCell:
    """單一全球經緯度覆蓋網格單元。"""

    lat_idx: int
    lon_idx: int
    min_lat: float
    max_lat: float
    min_lon: float
    max_lon: float
    step_deg: float

    @property
    def cell_id(self) -> str:
        """回傳具步長與索引資訊的穩定網格識別碼。"""
        return f"g{self.step_deg:g}_{self.lat_idx}_{self.lon_idx}"


def split_antimeridian_bbox(bbox: BBox) -> tuple[BBox, ...]:
    """將跨國際換日線的邊界框顯式拆分為兩段合法非跨線區段。

    多數外部 AIS API 不支援 min_lon > max_lon 的查詢語意，統一在此拆分可確保
    網格計算、覆蓋聲明與資料來源抓取使用一致的幾何區段。
    """
    if bbox.min_lon <= bbox.max_lon:
        return (bbox,)
    return (
        BBox(
            min_lat=bbox.min_lat,
            min_lon=bbox.min_lon,
            max_lat=bbox.max_lat,
            max_lon=_MAX_LON,
        ),
        BBox(
            min_lat=bbox.min_lat,
            min_lon=_MIN_LON,
            max_lat=bbox.max_lat,
            max_lon=bbox.max_lon,
        ),
    )


class GlobalGrid:
    """可設定步長的全球經緯度覆蓋網格（預設 10°×10°，共 18×36 = 648 格）。"""

    def __init__(self, step_deg: float = DEFAULT_GRID_STEP_DEG) -> None:
        step = _require_finite_float(step_deg, "step_deg")
        if not (0.0 < step <= 90.0):
            raise ValueError("step_deg must be within (0, 90]")

        lat_count = round(_LAT_SPAN / step)
        lon_count = round(_LON_SPAN / step)
        if (
            lat_count < 1
            or abs(lat_count * step - _LAT_SPAN) > _DIVISOR_TOLERANCE
            or lon_count < 1
            or abs(lon_count * step - _LON_SPAN) > _DIVISOR_TOLERANCE
        ):
            raise ValueError("step_deg must evenly divide 180.0 and 360.0")

        self._step_deg = step
        self._lat_count = lat_count
        self._lon_count = lon_count

    @property
    def step_deg(self) -> float:
        return self._step_deg

    @property
    def lat_count(self) -> int:
        return self._lat_count

    @property
    def lon_count(self) -> int:
        return self._lon_count

    def _make_cell(self, lat_idx: int, lon_idx: int) -> GridCell:
        min_lat = _MIN_LAT + lat_idx * self._step_deg
        max_lat = _MAX_LAT if lat_idx == self._lat_count - 1 else min_lat + self._step_deg
        min_lon = _MIN_LON + lon_idx * self._step_deg
        max_lon = _MAX_LON if lon_idx == self._lon_count - 1 else min_lon + self._step_deg
        return GridCell(
            lat_idx=lat_idx,
            lon_idx=lon_idx,
            min_lat=min_lat,
            max_lat=max_lat,
            min_lon=min_lon,
            max_lon=max_lon,
            step_deg=self._step_deg,
        )

    def _index_for_min(self, value: float, origin: float, count: int) -> int:
        raw = (value - origin) / self._step_deg
        idx = math.floor(raw + _BOUNDARY_TOLERANCE)
        return min(count - 1, max(0, idx))

    def _index_for_max(self, min_val: float, max_val: float, origin: float, count: int) -> int:
        min_idx = self._index_for_min(min_val, origin, count)
        if max_val == min_val:
            return min_idx
        raw = (max_val - origin) / self._step_deg
        # 當上界正好落在格線時減 1，避免覆蓋範圍無謂溢入相鄰網格
        idx = math.ceil(raw - _BOUNDARY_TOLERANCE) - 1
        return min(count - 1, max(min_idx, idx))

    def cell_for_point(self, lat: float, lon: float) -> GridCell:
        """回傳包含指定經緯度點的網格單元；極大邊界（90°、180°）併入最後一格。"""
        lat_val = _require_finite_float(lat, "lat")
        lon_val = _require_finite_float(lon, "lon")
        if not (_MIN_LAT <= lat_val <= _MAX_LAT):
            raise ValueError(f"lat must be within [{_MIN_LAT}, {_MAX_LAT}]")
        if not (_MIN_LON <= lon_val <= _MAX_LON):
            raise ValueError(f"lon must be within [{_MIN_LON}, {_MAX_LON}]")
        lat_idx = self._index_for_min(lat_val, _MIN_LAT, self._lat_count)
        lon_idx = self._index_for_min(lon_val, _MIN_LON, self._lon_count)
        return self._make_cell(lat_idx, lon_idx)

    def cells_for_bbox(self, bbox: BBox) -> tuple[GridCell, ...]:
        """計算邊界框涵蓋的所有網格單元（自動處理跨換日線拆分、去重與排序）。"""
        seen: dict[tuple[int, int], GridCell] = {}
        for segment in split_antimeridian_bbox(bbox):
            min_lat_idx = self._index_for_min(segment.min_lat, _MIN_LAT, self._lat_count)
            max_lat_idx = self._index_for_max(
                segment.min_lat, segment.max_lat, _MIN_LAT, self._lat_count
            )
            min_lon_idx = self._index_for_min(segment.min_lon, _MIN_LON, self._lon_count)
            max_lon_idx = self._index_for_max(
                segment.min_lon, segment.max_lon, _MIN_LON, self._lon_count
            )
            for lat_idx in range(min_lat_idx, max_lat_idx + 1):
                for lon_idx in range(min_lon_idx, max_lon_idx + 1):
                    key = (lat_idx, lon_idx)
                    if key not in seen:
                        seen[key] = self._make_cell(lat_idx, lon_idx)
        return tuple(seen[key] for key in sorted(seen))

    def all_cells(self) -> tuple[GridCell, ...]:
        """列出全球所有網格單元，依 (lat_idx, lon_idx) 排序。"""
        return tuple(
            self._make_cell(lat_idx, lon_idx)
            for lat_idx in range(self._lat_count)
            for lon_idx in range(self._lon_count)
        )


def dedupe_records(records: Iterable[AisRecord]) -> tuple[AisRecord, ...]:
    """依 (mmsi, position_at) 去重；衝突時保留 received_at 較新者並以來源與測站穩定打破平手。"""
    selected: dict[tuple[str, datetime], AisRecord] = {}
    for record in records:
        key = (record.mmsi, record.position_at)
        existing = selected.get(key)
        if existing is None or (
            record.received_at,
            record.source,
            record.station or "",
        ) > (
            existing.received_at,
            existing.source,
            existing.station or "",
        ):
            selected[key] = record
    return tuple(
        sorted(selected.values(), key=lambda item: (item.mmsi, item.position_at))
    )
