"""總覽指標端點：每次請求即時查詢，不快取。"""

from collections import Counter
from typing import Annotated

from fastapi import APIRouter, Depends

from api.db import Database
from api.dependencies import get_database, get_service_config
from api.errors import error_responses
from api.pipeline.timeutil import format_ms
from api.schemas.dashboard import (
    DashboardSummary,
    EventCounts,
    QualityScore,
    StationTotals,
    TrendBucket,
)
from api.service_config import ServiceConfig
from api.station_health import load_stations

router = APIRouter()

_HOUR_MS = 3_600_000
_DATA_TIMES = (
    "SELECT (SELECT MAX(event_time_ms) FROM ais_positions) AS ais,"
    " (SELECT MAX(event_time_ms) FROM rf_detections) AS rf,"
    " (SELECT MAX(event_time_ms) FROM station_heartbeats) AS heartbeat"
)


@router.get(
    "/dashboard/summary",
    responses=error_responses("host_not_allowed", "internal_error", "database_unavailable"),
)
def dashboard_summary(
    database: Annotated[Database, Depends(get_database, scope="function")],
    config: Annotated[ServiceConfig, Depends(get_service_config)],
) -> DashboardSummary:
    # 同一快照內查詢，管線重跑中各指標仍彼此一致
    with database.snapshot():
        data_ms = _data_time_ms(database)
        stations = load_stations(database, config.stations.heartbeat_stale_after_s)
        return DashboardSummary(
            data_time=None if data_ms is None else format_ms(data_ms),
            vessels_total=_count(database, "SELECT COUNT(*) AS total FROM vessels"),
            events_pending=_count(
                database,
                "SELECT COUNT(*) AS total FROM events"
                " WHERE is_current = 1 AND status = 'pending'",
            ),
            stations=StationTotals(
                total=stations.total,
                healthy=sum(item.health == "healthy" for item in stations.items),
            ),
            quality=_quality(database),
            event_trend=_event_trend(database, data_ms, config.dashboard.trend_window_h),
        )


def _count(database: Database, sql: str) -> int:
    return int(database.fetch_all(sql)[0]["total"])


def _data_time_ms(database: Database) -> int | None:
    newest = database.fetch_all(_DATA_TIMES)[0]
    return max((value for value in newest.values() if value is not None), default=None)


def _quality(database: Database) -> QualityScore:
    rows = database.fetch_all(
        "SELECT validation_status, COUNT(*) AS total FROM deduped_messages"
        " GROUP BY validation_status"
    )
    totals = {row["validation_status"]: row["total"] for row in rows}
    valid, quarantined = totals.get("valid", 0), totals.get("quarantined", 0)
    messages = valid + quarantined
    return QualityScore(
        score=valid / messages if messages else None, valid=valid, quarantined=quarantined
    )


def _event_trend(database: Database, data_ms: int | None, window_h: int) -> list[TrendBucket]:
    """以資料時間所在小時為最後一桶，往前共 window_h 個小時桶。"""
    if data_ms is None:
        return []
    end_ms = (data_ms // _HOUR_MS + 1) * _HOUR_MS
    start_ms = end_ms - window_h * _HOUR_MS
    rows = database.fetch_all(
        "SELECT event_type, started_at_ms FROM events"
        " WHERE is_current = 1 AND started_at_ms >= ? AND started_at_ms < ?",
        (start_ms, end_ms),
    )
    buckets: list[Counter[str]] = [Counter() for _ in range(window_h)]
    for row in rows:
        buckets[(row["started_at_ms"] - start_ms) // _HOUR_MS][row["event_type"]] += 1
    return [
        TrendBucket(
            bucket_start=format_ms(start_ms + index * _HOUR_MS), counts=EventCounts(**counts)
        )
        for index, counts in enumerate(buckets)
    ]
