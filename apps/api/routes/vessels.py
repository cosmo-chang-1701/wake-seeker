"""船舶清單與軌跡端點。"""

from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query

from api.db import Database
from api.dependencies import get_database
from api.errors import ApiError, error_responses
from api.schemas.common import ItemList
from api.schemas.vessels import TrackPoint, Vessel, VesselTrack
from api.time_range import TimeRange, get_time_range

router = APIRouter()

# 單次回應的筆數上限，避免回應隨資料量無限成長；經驗值，與 /detections 一致。
# 預設即上限，未指定 limit 的既有呼叫端在此筆數內拿到的資料不變
_MAX_LIMIT = 5000
# 超過 64 位元整數的位移量會讓資料庫驅動丟出例外
_MAX_OFFSET = 2**63 - 1

_Limit = Annotated[int, Query(ge=1, le=_MAX_LIMIT)]

_SELECT_VESSELS = (
    "SELECT mmsi, ship_type, last_raw_id, batch_id, last_event_time, lat, lon, sog, cog"
    " FROM vessels ORDER BY mmsi LIMIT ? OFFSET ?"
)
# LEFT JOIN：衍生特徵階段尚未執行時，定位本身仍須顯示
_SELECT_TRACK = (
    "SELECT p.raw_id, p.event_time, p.lat, p.lon, p.sog, p.cog, p.station_id,"
    " p.late_arrival, p.clock_offset_ms, e.raw_id AS enriched_raw_id, e.prev_raw_id,"
    " e.is_gap, e.is_jump, e.segment_break"
    " FROM ais_positions p LEFT JOIN ais_enrichments e ON e.raw_id = p.raw_id"
)
_HAS_POSITION = "SELECT 1 AS found FROM ais_positions WHERE mmsi = ? LIMIT 1"


@router.get(
    "/vessels",
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def list_vessels(
    database: Annotated[Database, Depends(get_database, scope="function")],
    limit: _Limit = _MAX_LIMIT,
    offset: Annotated[int, Query(ge=0, le=_MAX_OFFSET)] = 0,
) -> ItemList[Vessel]:
    # total 與本頁內容須來自同一份資料
    with database.snapshot():
        total = database.fetch_all("SELECT COUNT(*) AS total FROM vessels")[0]["total"]
        rows = database.fetch_all(_SELECT_VESSELS, (limit, offset))
    return ItemList[Vessel](items=[Vessel(**row) for row in rows], total=total)


@router.get(
    "/vessels/{mmsi}/track",
    responses=error_responses(
        "host_not_allowed",
        "vessel_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def get_vessel_track(
    mmsi: Annotated[str, Path(pattern=r"^[0-9]{9}$")],
    time_range: Annotated[TimeRange, Depends(get_time_range)],
    database: Annotated[Database, Depends(get_database, scope="function")],
    limit: _Limit = _MAX_LIMIT,
) -> VesselTrack:
    # 軌跡、總數與存在性檢查須看到同一份資料，避免重跑中途給出矛盾結果
    with database.snapshot():
        total, rows = _load_track(database, mmsi, time_range, limit)
        if not rows and not database.fetch_all(_HAS_POSITION, (mmsi,)):
            raise ApiError(404, "vessel_not_found", "找不到此船舶的定位資料")
    return VesselTrack(mmsi=mmsi, points=build_track_points(rows), total=total)


def _load_track(
    database: Database, mmsi: str, time_range: TimeRange, limit: int
) -> tuple[int, list[dict[str, Any]]]:
    """回傳時間範圍內的總點數，以及其中最新的至多 limit 點（依時間由舊到新）。"""
    clauses, params = time_range.filters("p.event_time_ms")
    where = " WHERE " + " AND ".join(["p.mmsi = ?", *clauses])
    counted = database.fetch_all(
        f"SELECT COUNT(*) AS total FROM ais_positions p{where}", (mmsi, *params)
    )
    # 超量時保留最新的點：由新到舊取 limit 筆，再反轉回時間順序
    newest = database.fetch_all(
        f"{_SELECT_TRACK}{where} ORDER BY p.event_time_ms DESC, p.raw_id DESC LIMIT ?",
        (mmsi, *params, limit),
    )
    return counted[0]["total"], newest[::-1]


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
