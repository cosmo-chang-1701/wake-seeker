"""感測站健康判定：站點清單與總覽指標共用，兩邊的結果才不會不一致。"""

from typing import Any

from api.db import Database
from api.schemas.stations import StationHealth, StationItem, StationList

# 同時間的心跳以 raw_id 決定先後，重複查詢的結果才穩定
_LATEST_HEARTBEATS = (
    "SELECT station_id, status, event_time, event_time_ms, reported_clock_offset_ms,"
    " buffered_records, heartbeat_count FROM ("
    "SELECT h.*, ROW_NUMBER() OVER (PARTITION BY h.station_id"
    " ORDER BY h.event_time_ms DESC, h.raw_id DESC) AS heartbeat_rank,"
    " COUNT(*) OVER (PARTITION BY h.station_id) AS heartbeat_count"
    " FROM station_heartbeats h) ranked WHERE heartbeat_rank = 1"
)


def load_stations(database: Database, stale_after_s: int) -> StationList:
    rows = database.fetch_all(_LATEST_HEARTBEATS)
    # 合成資料是固定的過去日期，故以資料內最新時間為基準而非系統時鐘
    newest = max(rows, key=lambda row: row["event_time_ms"], default=None)
    if newest is None:
        return StationList(items=[], total=0, reference_time=None)
    stale_before_ms = newest["event_time_ms"] - stale_after_s * 1000
    # 在程式端排序：兩種資料庫的字串定序不同
    items = [
        _station_item(row, stale_before_ms)
        for row in sorted(rows, key=lambda row: row["station_id"])
    ]
    return StationList(items=items, total=len(items), reference_time=newest["event_time"])


def _station_item(row: dict[str, Any], stale_before_ms: int) -> StationItem:
    is_stale = row["event_time_ms"] < stale_before_ms
    return StationItem(
        station_id=row["station_id"],
        health=_health(row["status"], is_stale),
        reported_status=row["status"],
        is_stale=is_stale,
        last_heartbeat_at=row["event_time"],
        reported_clock_offset_ms=row["reported_clock_offset_ms"],
        buffered_records=row["buffered_records"],
        heartbeat_count=row["heartbeat_count"],
    )


def _health(status: str, is_stale: bool) -> StationHealth:
    if is_stale or status == "offline":
        return "offline"
    return "degraded" if status == "degraded" else "healthy"
