"""船舶清單與軌跡端點。"""

from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path

from api.db import Database
from api.dependencies import get_database
from api.errors import ApiError
from api.schemas.common import ItemList
from api.schemas.vessels import TrackPoint, Vessel, VesselTrack
from api.time_range import TimeRange, get_time_range

router = APIRouter()

_SELECT_VESSELS = (
    "SELECT mmsi, ship_type, last_raw_id, batch_id, last_event_time, lat, lon, sog, cog"
    " FROM vessels ORDER BY mmsi"
)
# LEFT JOIN：衍生特徵階段尚未執行時，定位本身仍須顯示
_SELECT_TRACK = (
    "SELECT p.raw_id, p.event_time, p.lat, p.lon, p.sog, p.cog, p.station_id,"
    " p.late_arrival, p.clock_offset_ms, e.raw_id AS enriched_raw_id, e.prev_raw_id,"
    " e.is_gap, e.is_jump, e.segment_break"
    " FROM ais_positions p LEFT JOIN ais_enrichments e ON e.raw_id = p.raw_id"
)
_HAS_POSITION = "SELECT 1 AS found FROM ais_positions WHERE mmsi = ? LIMIT 1"


@router.get("/vessels")
def list_vessels(
    database: Annotated[Database, Depends(get_database, scope="function")],
) -> ItemList[Vessel]:
    items = [Vessel(**row) for row in database.fetch_all(_SELECT_VESSELS)]
    return ItemList[Vessel](items=items, total=len(items))


@router.get("/vessels/{mmsi}/track")
def get_vessel_track(
    mmsi: Annotated[str, Path(pattern=r"^[0-9]{9}$")],
    time_range: Annotated[TimeRange, Depends(get_time_range)],
    database: Annotated[Database, Depends(get_database, scope="function")],
) -> VesselTrack:
    # 軌跡與存在性檢查須看到同一份資料，避免重跑中途給出矛盾結果
    with database.snapshot():
        rows = _load_track(database, mmsi, time_range)
        if not rows and not database.fetch_all(_HAS_POSITION, (mmsi,)):
            raise ApiError(404, "vessel_not_found", "找不到此船舶的定位資料")
    return VesselTrack(mmsi=mmsi, points=build_track_points(rows))


def _load_track(database: Database, mmsi: str, time_range: TimeRange) -> list[dict[str, Any]]:
    clauses, params = time_range.filters("p.event_time_ms")
    where = " AND ".join(["p.mmsi = ?", *clauses])
    return database.fetch_all(
        f"{_SELECT_TRACK} WHERE {where} ORDER BY p.event_time_ms, p.raw_id", (mmsi, *params)
    )


def build_track_points(rows: Sequence[dict[str, Any]]) -> list[TrackPoint]:
    """rows 須已依時間與 raw_id 排序。"""
    previous_ids = [None, *(row["raw_id"] for row in rows)]
    return [
        _track_point(row, previous_raw_id)
        for row, previous_raw_id in zip(rows, previous_ids, strict=False)
    ]


def breaks_segment(row: dict[str, Any], previous_raw_id: str | None) -> bool:
    """是否不可與前一個回傳點連線。

    儲存的旗標是相對於同批次內容的前一筆定位；若回傳的前一點並非該筆
    （多批次交錯或範圍裁切），旗標無法代表這段連線，一律視為中斷。
    """
    if previous_raw_id is None or row["enriched_raw_id"] is None:
        return True
    return bool(row["segment_break"]) or row["prev_raw_id"] != previous_raw_id


def _track_point(row: dict[str, Any], previous_raw_id: str | None) -> TrackPoint:
    # 多餘的查詢欄位由 pydantic 忽略；無衍生特徵時 is_gap／is_jump 本即為 NULL
    return TrackPoint(**{**row, "segment_break": breaks_segment(row, previous_raw_id)})
