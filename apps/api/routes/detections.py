"""偵測紀錄端點。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from api.db import Database
from api.dependencies import get_database
from api.errors import error_responses
from api.schemas.common import ItemList
from api.schemas.detections import CorrelationStatus, Detection
from api.time_range import TimeRange, get_time_range

router = APIRouter()

_MAX_LIMIT = 5000
# 超出 64 位元整數的 offset 會讓資料庫驅動程式直接出錯
_MAX_OFFSET = 2**63 - 1

_FROM = (
    " FROM rf_detections d LEFT JOIN correlations c"
    " ON c.kind = 'rf_ais' AND c.anchor_raw_id = d.raw_id AND c.is_current = 1"
)
_COLUMNS = (
    "d.raw_id, d.detection_id, d.station_id, d.event_time, d.lat, d.lon,"
    " d.position_uncertainty_m, d.signal_strength_dbm, d.freq_mhz, d.fingerprint_id,"
    " d.late_arrival, d.clock_offset_ms, c.status AS correlation_status, c.mmsi,"
    " c.confidence, c.confidence_level"
)


@router.get(
    "/detections",
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def list_detections(
    time_range: Annotated[TimeRange, Depends(get_time_range)],
    database: Annotated[Database, Depends(get_database, scope="function")],
    correlation_status: CorrelationStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=_MAX_LIMIT)] = 500,
    offset: Annotated[int, Query(ge=0, le=_MAX_OFFSET)] = 0,
) -> ItemList[Detection]:
    where, params = _build_filter(time_range, correlation_status)
    # total 與本頁內容須來自同一份資料
    with database.snapshot():
        total = database.fetch_all(f"SELECT COUNT(*) AS total{_FROM}{where}", params)[0]["total"]
        rows = database.fetch_all(
            f"SELECT {_COLUMNS}{_FROM}{where}"
            " ORDER BY d.event_time_ms DESC, d.raw_id LIMIT ? OFFSET ?",
            (*params, limit, offset),
        )
    return ItemList[Detection](items=[Detection(**row) for row in rows], total=total)


def _build_filter(
    time_range: TimeRange, correlation_status: CorrelationStatus | None
) -> tuple[str, list[object]]:
    clauses, bounds = time_range.filters("d.event_time_ms")
    params: list[object] = [*bounds]
    if correlation_status is not None:
        clauses.append("c.status = ?")
        params.append(correlation_status)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, params
