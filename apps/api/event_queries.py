"""事件清單與證據鏈查詢。"""

import json
from typing import Any

from pydantic import TypeAdapter

from api.db import Database
from api.pipeline.queries import in_batch_content
from api.schemas.common import EventStatus, EventTypeName, ItemList
from api.schemas.events import (
    CorrelationEvidence,
    DispositionRecord,
    EventDetail,
    EventDetails,
    EventSummary,
    RecordTrace,
    ScoreComponent,
    TrackFragmentPoint,
    TrackSide,
)

_SUMMARY_COLUMNS = ", ".join(EventSummary.model_fields)
_DISPOSITION_COLUMNS = ", ".join(DispositionRecord.model_fields)
_DETAILS: TypeAdapter[EventDetails] = TypeAdapter(EventDetails)


def list_events(
    database: Database,
    *,
    status: EventStatus | None,
    event_type: EventTypeName | None,
    batch_id: str | None,
    include_superseded: bool,
    limit: int,
    offset: int,
) -> ItemList[EventSummary]:
    clauses: list[str] = []
    params: list[object] = []
    if not include_superseded:
        clauses.append("is_current = 1")
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if event_type is not None:
        clauses.append("event_type = ?")
        params.append(event_type)
    if batch_id is not None:
        # 與品質報告同一口徑：跨批次重複內容的事件由最早批次持有，仍屬於後到批次的內容
        clauses.append(in_batch_content("anchor_raw_id"))
        params.append(batch_id)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    # 總數與分頁須出自同一份資料狀態
    with database.snapshot():
        total = database.fetch_all(f"SELECT COUNT(*) AS total FROM events{where}", params)
        rows = database.fetch_all(
            f"SELECT {_SUMMARY_COLUMNS} FROM events{where}"
            " ORDER BY started_at_ms DESC, event_id LIMIT ? OFFSET ?",
            [*params, limit, offset],
        )
    return ItemList[EventSummary](
        items=[EventSummary.model_validate(row) for row in rows], total=total[0]["total"]
    )


def find_event(database: Database, event_id: str) -> EventSummary | None:
    rows = database.fetch_all(
        f"SELECT {_SUMMARY_COLUMNS} FROM events WHERE event_id = ?", (event_id,)
    )
    return EventSummary.model_validate(rows[0]) if rows else None


def get_event_detail(database: Database, event_id: str) -> EventDetail | None:
    with database.snapshot():
        rows = database.fetch_all(
            f"SELECT {_SUMMARY_COLUMNS}, anchor_raw_id, details_json FROM events"
            " WHERE event_id = ?",
            (event_id,),
        )
        if not rows:
            return None
        event = rows[0]
        details = json.loads(event["details_json"])
        return EventDetail.model_validate(
            {
                **event,
                "details": _DETAILS.validate_python({**details, "kind": event["event_type"]}),
                "track_fragment": _track_fragment(
                    database, event["event_type"], event["anchor_raw_id"], details
                ),
                "correlations": _correlations(database, event_id),
                "dispositions": _dispositions(database, event_id),
            }
        )


def _track_sides(
    event_type: str, anchor_raw_id: str, details: dict[str, Any]
) -> dict[str, TrackSide]:
    """回傳軌跡片段各定位位於事件之前或之後；暗目標與站台事件沒有 AIS 軌跡。"""
    if event_type == "ais_gap":
        before: list[str] = details["track_before"]
        after: list[str] = details["track_after"]
    elif event_type == "implausible_jump":
        before, after = [details["previous_raw_id"]], [anchor_raw_id]
    else:
        return {}
    sides: dict[str, TrackSide] = {raw_id: "before" for raw_id in before}
    sides.update({raw_id: "after" for raw_id in after})
    return sides


def _track_fragment(
    database: Database, event_type: str, anchor_raw_id: str, details: dict[str, Any]
) -> list[TrackFragmentPoint]:
    sides = _track_sides(event_type, anchor_raw_id, details)
    if not sides:
        return []
    # 事後移入隔離區的定位不再視為可信軌跡，故不列出；原文仍可由關聯紀錄回溯
    rows = database.fetch_all(
        "SELECT raw_id, event_time, lat, lon, sog, cog FROM ais_positions"
        f" WHERE raw_id IN ({', '.join('?' for _ in sides)})"
        " ORDER BY event_time_ms, raw_id",
        list(sides),
    )
    return [TrackFragmentPoint.model_validate({**r, "side": sides[r["raw_id"]]}) for r in rows]


def _correlations(database: Database, event_id: str) -> list[CorrelationEvidence]:
    rows = database.fetch_all(
        "SELECT l.role, c.correlation_id, c.kind, c.status, c.mmsi, c.candidate_count,"
        " c.time_delta_ms, c.distance_m, c.gate_m, c.confidence, c.confidence_level,"
        " c.components_json, c.fingerprint_mmsi, c.fingerprint_support, c.fingerprint_share,"
        " c.is_current, c.anchor_raw_id, c.matched_raw_id"
        " FROM event_correlations l"
        " JOIN correlations c ON c.correlation_id = l.correlation_id"
        " JOIN normalized_messages n ON n.raw_id = c.anchor_raw_id"
        " WHERE l.event_id = ?"
        " ORDER BY CASE l.role WHEN 'subject' THEN 0 ELSE 1 END,"
        " n.event_time_ms, c.correlation_id",
        (event_id,),
    )
    traces = _traces(database, event_id)
    return [
        CorrelationEvidence.model_validate(
            {
                **row,
                "components": _components(row["components_json"]),
                "anchor": traces[row["anchor_raw_id"]],
                "matched": (
                    None if row["matched_raw_id"] is None else traces[row["matched_raw_id"]]
                ),
            }
        )
        for row in rows
    ]


def _components(components_json: str) -> list[ScoreComponent]:
    return [
        ScoreComponent.model_validate({"name": name, **score})
        for name, score in json.loads(components_json).items()
    ]


def _traces(database: Database, event_id: str) -> dict[str, RecordTrace]:
    """一次取回事件全部關聯紀錄的原文；以子查詢篩選，佐證筆數多時不受參數上限限制。"""
    linked = (
        "SELECT c.{column} FROM event_correlations l"
        " JOIN correlations c ON c.correlation_id = l.correlation_id WHERE l.event_id = ?"
    )
    # 型別表的列可能已移入隔離區，故以 LEFT JOIN 取座標
    rows = database.fetch_all(
        "SELECT n.raw_id, r.batch_id, r.source, r.content_hash, r.received_at,"
        " n.reported_time, n.event_time, n.clock_offset_ms, n.late_arrival, n.station_id,"
        " COALESCE(a.lat, d.lat) AS lat, COALESCE(a.lon, d.lon) AS lon,"
        " d.position_uncertainty_m, n.fields_json AS normalized_json,"
        " r.payload AS raw_payload"
        " FROM normalized_messages n"
        " JOIN raw_messages r ON r.raw_id = n.raw_id"
        " LEFT JOIN ais_positions a ON a.raw_id = n.raw_id"
        " LEFT JOIN rf_detections d ON d.raw_id = n.raw_id"
        f" WHERE n.raw_id IN ({linked.format(column='anchor_raw_id')}"
        f" UNION {linked.format(column='matched_raw_id')})",
        (event_id, event_id),
    )
    return {row["raw_id"]: RecordTrace.model_validate(row) for row in rows}


def _dispositions(database: Database, event_id: str) -> list[DispositionRecord]:
    rows = database.fetch_all(
        f"SELECT {_DISPOSITION_COLUMNS} FROM event_dispositions"
        " WHERE event_id = ? ORDER BY seq DESC",
        (event_id,),
    )
    return [DispositionRecord.model_validate(row) for row in rows]
