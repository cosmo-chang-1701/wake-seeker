"""事件清單與證據鏈查詢。"""

import json
import math
from typing import Any, TypeGuard

from pydantic import TypeAdapter

from api.db import Database
from api.pipeline.queries import in_batch_content
from api.schemas.common import EventStatus, EventTypeName, ItemList
from api.schemas.events import (
    DISPOSITION_COLUMNS,
    CorrelationEvidence,
    DispositionRecord,
    EventDetail,
    EventDetails,
    EventSummary,
    GapEvidence,
    RecordTrace,
    ScoreComponent,
    TrackFragmentPoint,
    TrackSide,
    VersionedItemList,
)

_SUMMARY_COLUMNS = ", ".join(EventSummary.model_fields)
_DETAILS: TypeAdapter[EventDetails] = TypeAdapter(EventDetails)

# 以下三項限制事件明細的回應大小，皆為經驗值：僅限制回傳內容，儲存的資料、
# 處置當下的證據快照與 evidence_changed 的比對範圍都不受影響。超出的部分由分頁與單筆端點讀取
# 回傳的關聯紀錄上限，同時是分頁端點的單頁上限；每筆最多附帶兩份原始紀錄的原文
MAX_CORRELATIONS = 200
# ais_gap 判定依據所列的佐證上限。事件主體占一筆關聯紀錄，扣除後在管線完整執行後，
# 清單上的每個 raw_id 都有對應的關聯紀錄可看（兩者同依事件時間與 raw_id 排序）
_MAX_GAP_EVIDENCE = MAX_CORRELATIONS - 1
# 附上證據快照的處置筆數（由新到舊），處置紀錄本身全數回傳。這裡只限制份數：每份快照
# 收錄全部關聯，大小仍隨關聯筆數成長
_MAX_DISPOSITION_SNAPSHOTS = 20

_LINKED_CORRELATIONS = (
    " FROM event_correlations l"
    " JOIN correlations c ON c.correlation_id = l.correlation_id"
    " JOIN normalized_messages n ON n.raw_id = c.anchor_raw_id"
    " WHERE l.event_id = ?"
)

# 快照格式版本。任何鍵的增刪、更名或語意改變都須遞增，並保留舊版的建構方式才能比對舊紀錄；
# 不認得的版本一律視為無法比對，避免把格式差異誤報為證據變更。
# 鍵一律逐一列出，不沿用資料表或 details_json 的全部內容，內部欄位異動才不會悄悄改變格式
EVIDENCE_VERSION = 1
_EVIDENCE_EVENT_KEYS = (
    "event_type",
    "mmsi",
    "station_id",
    "started_at",
    "ended_at",
    "lat",
    "lon",
    "position_uncertainty_m",
    "confidence",
)
_EVIDENCE_LINK_KEYS = (
    "correlation_id",
    "kind",
    "status",
    "mmsi",
    "anchor_raw_id",
    "matched_raw_id",
    "candidate_count",
    "time_delta_ms",
    "distance_m",
    "gate_m",
    "confidence",
    "confidence_level",
    "fingerprint_mmsi",
    "fingerprint_support",
    "fingerprint_share",
)
# 原文不可變，但校正後的時間與座標會隨管線重跑改變，故須連同數值一起保存。
# 明細另顯示的回報時間（即 event_time + clock_offset_ms）、站台、其他正規化欄位、接收時間與
# 內容雜湊不收：皆可憑 raw_id 由不可變的原始紀錄推得
_EVIDENCE_RECORD_KEYS = (
    "raw_id",
    "event_time",
    "clock_offset_ms",
    "late_arrival",
    "lat",
    "lon",
    "position_uncertainty_m",
)
_EVIDENCE_DETAIL_KEYS: dict[str, tuple[str, ...]] = {
    "dark_target": (
        "signal_strength_dbm",
        "threshold_dbm",
        "gate_m",
        "candidate_count",
        "label",
        "model_name",
        "model_version",
    ),
    "ais_gap": ("duration_s", "threshold_s"),
    "implausible_jump": ("implied_speed_kn", "speed_limit_kn", "distance_m", "elapsed_s"),
    "station_degraded": (
        "duration_s",
        "abnormal_heartbeats",
        "offline_heartbeats",
        "min_heartbeats",
        "max_buffered_records",
        "recovered",
    ),
}
_PROBABILITY_LABELS = ("known_vessel", "unknown_target", "noise")
_GAP_EVIDENCE_KEYS = ("raw_id", "detection_id", "basis")
_COMPONENT_NAMES = ("spatial", "temporal", "fingerprint", "course")
_COMPONENT_KEYS = ("value", "weight")

# 快照與現行證據的浮點數容差。同一份資料重算可能因運算順序或函式庫版本出現末位差異；
# 相對與絕對容差 1e-9（經緯度上僅公分級）遠小於畫面顯示精度與任何判定門檻
_EVIDENCE_FLOAT_TOLERANCE = 1e-9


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
                "details": _response_details(event["event_type"], details),
                "track_fragment": _track_fragment(
                    database, event["event_type"], event["anchor_raw_id"], details
                ),
                "correlations": _correlations(
                    database, event_id, limit=MAX_CORRELATIONS, offset=0
                ),
                "correlations_total": _count_correlations(database, event_id),
                "dispositions": _dispositions(database, event_id),
                "data_version": _data_version(database),
            }
        )


def _data_version(database: Database) -> int:
    """最近一次成功管線階段的序號，須與所描述的資料在同一快照內讀取。

    各階段的資料與成功紀錄在同一交易提交，失敗的階段已回滾，故只計成功者。不分批次：寧可在
    無關批次執行後多要求一次重新載入，也不漏掉跨批次的改寫。
    """
    rows = database.fetch_all(
        "SELECT COALESCE(MAX(run_seq), 0) AS version FROM pipeline_runs WHERE status = 'success'"
    )
    return int(rows[0]["version"])


def list_correlations(
    database: Database, event_id: str, *, limit: int, offset: int
) -> VersionedItemList[CorrelationEvidence] | None:
    """事件明細關聯紀錄的任一頁，排序與明細相同。事件不存在時回傳 None。"""
    with database.snapshot():
        if find_event(database, event_id) is None:
            return None
        return VersionedItemList[CorrelationEvidence](
            items=_correlations(database, event_id, limit=limit, offset=offset),
            total=_count_correlations(database, event_id),
            data_version=_data_version(database),
        )


def list_gap_evidence(
    database: Database, event_id: str, *, limit: int, offset: int
) -> VersionedItemList[GapEvidence] | None:
    """ais_gap 判定依據所列佐證的任一頁；其他事件類型沒有佐證。事件不存在時回傳 None。"""
    with database.snapshot():
        rows = database.fetch_all(
            "SELECT event_type, details_json FROM events WHERE event_id = ?", (event_id,)
        )
        version = _data_version(database)
    if not rows:
        return None
    (event,) = rows
    # 佐證存在單一欄位的 JSON 內，兩種方言沒有共通的 SQL 可分頁，故讀出該列後切片
    evidence = (
        json.loads(event["details_json"])["evidence"] if event["event_type"] == "ais_gap" else []
    )
    return VersionedItemList[GapEvidence](
        items=[GapEvidence.model_validate(item) for item in evidence[offset : offset + limit]],
        total=len(evidence),
        data_version=version,
    )


def get_disposition(
    database: Database, event_id: str, disposition_id: str
) -> tuple[bool, DispositionRecord | None]:
    """單筆處置紀錄，一律附上證據快照。

    回傳（事件是否存在, 紀錄）；紀錄不存在或屬於其他事件時為 None。
    """
    with database.snapshot():
        if find_event(database, event_id) is None:
            return False, None
        rows = database.fetch_all(
            f"SELECT {', '.join(DISPOSITION_COLUMNS)} FROM event_dispositions"
            " WHERE disposition_id = ? AND event_id = ?",
            (disposition_id, event_id),
        )
        if not rows:
            return True, None
        current = json.loads(current_evidence(database, event_id))
        return True, _disposition(rows[0], attach_snapshot=True, current=current)


def _response_details(event_type: str, details: dict[str, Any]) -> EventDetails:
    if event_type == "ais_gap":
        evidence = details["evidence"]
        details = {
            **details,
            "evidence": evidence[:_MAX_GAP_EVIDENCE],
            "evidence_total": len(evidence),
        }
    return _DETAILS.validate_python({**details, "kind": event_type})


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


def _count_correlations(database: Database, event_id: str) -> int:
    rows = database.fetch_all(f"SELECT COUNT(*) AS total{_LINKED_CORRELATIONS}", (event_id,))
    return int(rows[0]["total"])


def _correlations(
    database: Database, event_id: str, *, limit: int, offset: int
) -> list[CorrelationEvidence]:
    """事件主體排最前，超量時被省略的必定是時間較晚的佐證。

    correlation_id 在單一事件內不重複，排序因此沒有並列，分頁之間不會遺漏或重複。
    """
    rows = database.fetch_all(
        "SELECT l.role, c.correlation_id, c.kind, c.status, c.mmsi, c.candidate_count,"
        " c.time_delta_ms, c.distance_m, c.gate_m, c.confidence, c.confidence_level,"
        " c.components_json, c.fingerprint_mmsi, c.fingerprint_support, c.fingerprint_share,"
        " c.is_current, c.anchor_raw_id, c.matched_raw_id"
        f"{_LINKED_CORRELATIONS}"
        " ORDER BY CASE l.role WHEN 'subject' THEN 0 ELSE 1 END,"
        " n.event_time_ms, c.correlation_id LIMIT ? OFFSET ?",
        (event_id, limit, offset),
    )
    linked = {row[key] for row in rows for key in ("anchor_raw_id", "matched_raw_id")}
    traces = _traces(database, sorted(linked - {None}))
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


def _traces(database: Database, raw_ids: list[str]) -> dict[str, RecordTrace]:
    """一次取回回傳中關聯紀錄的原文。

    raw_ids 至多為 MAX_CORRELATIONS 的兩倍，遠低於兩種方言的參數上限。
    """
    # PostgreSQL 不接受空的 IN ()
    if not raw_ids:
        return {}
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
        f" WHERE n.raw_id IN ({', '.join('?' for _ in raw_ids)})",
        raw_ids,
    )
    return {row["raw_id"]: RecordTrace.model_validate(row) for row in rows}


def _evidence_sql(track_points: int) -> str:
    """事件、連結、紀錄與軌跡定位以 UNION ALL 併成單一查詢。

    骨架欄位皆為文字，兩種方言型別一致。PostgreSQL 不接受空的 IN ()，沒有軌跡時省略該段。
    """
    track = ""
    if track_points:
        track = (
            " UNION ALL"
            " SELECT 'track', NULL, NULL, raw_id FROM ais_positions"
            f" WHERE raw_id IN ({', '.join('?' for _ in range(track_points))})"
        )
    return (
        "SELECT s.section, s.role,"
        " e.event_type, e.mmsi, e.station_id, e.started_at, e.ended_at, e.lat, e.lon,"
        " e.position_uncertainty_m, e.confidence, e.details_json, e.is_current,"
        f" {', '.join(f'c.{key} AS link_{key}' for key in _EVIDENCE_LINK_KEYS)},"
        " c.components_json AS link_components_json, c.is_current AS link_is_current,"
        " s.raw_id AS record_raw_id, n.event_time AS record_event_time,"
        " n.clock_offset_ms AS record_clock_offset_ms, n.late_arrival AS record_late_arrival,"
        " COALESCE(a.lat, d.lat) AS record_lat, COALESCE(a.lon, d.lon) AS record_lon,"
        " d.position_uncertainty_m AS record_position_uncertainty_m,"
        " a.event_time AS track_event_time, a.event_time_ms AS track_event_time_ms,"
        " a.sog AS track_sog, a.cog AS track_cog"
        " FROM ("
        "SELECT 'event' AS section, NULL AS role, NULL AS correlation_id, NULL AS raw_id"
        " UNION ALL"
        " SELECT 'link', role, correlation_id, NULL FROM event_correlations WHERE event_id = ?"
        " UNION ALL"
        " SELECT 'record', NULL, NULL, raw_id FROM normalized_messages WHERE raw_id IN ("
        "SELECT k.anchor_raw_id FROM event_correlations l"
        " JOIN correlations k ON k.correlation_id = l.correlation_id WHERE l.event_id = ?"
        " UNION SELECT k.matched_raw_id FROM event_correlations l"
        " JOIN correlations k ON k.correlation_id = l.correlation_id WHERE l.event_id = ?)"
        f"{track}"
        ") s"
        " LEFT JOIN events e ON s.section = 'event' AND e.event_id = ?"
        " LEFT JOIN correlations c ON c.correlation_id = s.correlation_id"
        " LEFT JOIN normalized_messages n ON n.raw_id = s.raw_id"
        " LEFT JOIN ais_positions a ON a.raw_id = s.raw_id"
        " LEFT JOIN rf_detections d ON d.raw_id = s.raw_id"
    )


def current_evidence(database: Database, event_id: str) -> str:
    """事件此刻在明細畫面上的判定依據，序列化為正規 JSON。事件須存在。

    呼叫端須在 database.snapshot() 內，或在已更新（即鎖住）該事件列的寫入交易中：軌跡定位的
    raw_id 存在 details_json，須先行讀出，其間該列不可被重跑改寫。連結、紀錄與軌跡仍以單一查詢
    讀取，PostgreSQL 寫入交易中各句查詢各自取快照，分次讀取可能混入重跑前後的資料。
    """
    (target,) = database.fetch_all(
        "SELECT event_type, anchor_raw_id, details_json FROM events WHERE event_id = ?",
        (event_id,),
    )
    sides = _track_sides(
        target["event_type"], target["anchor_raw_id"], json.loads(target["details_json"])
    )
    rows = database.fetch_all(
        _evidence_sql(len(sides)), (event_id, event_id, event_id, *sides, event_id)
    )
    sections: dict[str, list[dict[str, Any]]] = {
        "event": [],
        "link": [],
        "record": [],
        "track": [],
    }
    for row in rows:
        sections[row["section"]].append(row)
    (event,) = sections["event"]
    details = json.loads(event["details_json"])
    evidence = {
        "version": EVIDENCE_VERSION,
        **{key: event[key] for key in _EVIDENCE_EVENT_KEYS},
        # 重跑後不再成立的事件只改此旗標，其餘欄位與連結原封不動
        "is_current": bool(event["is_current"]),
        "details": _evidence_details(event["event_type"], details),
        # 排序一律在此進行，不受資料庫定序規則影響
        "links": sorted(
            map(_evidence_link, sections["link"]),
            key=lambda link: (link["role"], link["correlation_id"]),
        ),
        "records": sorted(
            map(_evidence_record, sections["record"]), key=lambda record: record["raw_id"]
        ),
        "track": _evidence_track(sections["track"], sides),
    }
    return json.dumps(evidence, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _evidence_details(event_type: str, details: dict[str, Any]) -> dict[str, Any]:
    selected = {key: details[key] for key in _EVIDENCE_DETAIL_KEYS[event_type]}
    if event_type == "dark_target":
        selected["probabilities"] = {
            label: details["probabilities"][label] for label in _PROBABILITY_LABELS
        }
    elif event_type == "ais_gap":
        selected["evidence"] = [
            {key: item[key] for key in _GAP_EVIDENCE_KEYS} for item in details["evidence"]
        ]
    return selected


def _evidence_link(row: dict[str, Any]) -> dict[str, Any]:
    components = json.loads(row["link_components_json"])
    return {
        **{key: row[f"link_{key}"] for key in _EVIDENCE_LINK_KEYS},
        "role": row["role"],
        "is_current": bool(row["link_is_current"]),
        "components": {
            name: {key: components[name][key] for key in _COMPONENT_KEYS}
            for name in _COMPONENT_NAMES
            if name in components
        },
    }


def _evidence_record(row: dict[str, Any]) -> dict[str, Any]:
    record = {key: row[f"record_{key}"] for key in _EVIDENCE_RECORD_KEYS}
    record["late_arrival"] = bool(record["late_arrival"])
    return record


def _evidence_track(
    rows: list[dict[str, Any]], sides: dict[str, TrackSide]
) -> list[dict[str, Any]]:
    """與 _track_fragment 同一口徑：只列仍在定位表的點，依時間排序。"""
    shown = sorted(rows, key=lambda row: (row["track_event_time_ms"], row["record_raw_id"]))
    return [
        {
            "raw_id": row["record_raw_id"],
            "side": sides[row["record_raw_id"]],
            "event_time": row["track_event_time"],
            "lat": row["record_lat"],
            "lon": row["record_lon"],
            "sog": row["track_sog"],
            "cog": row["track_cog"],
        }
        for row in shown
    ]


def _dispositions(database: Database, event_id: str) -> list[DispositionRecord]:
    rows = database.fetch_all(
        f"SELECT {', '.join(DISPOSITION_COLUMNS)} FROM event_dispositions"
        " WHERE event_id = ? ORDER BY seq DESC",
        (event_id,),
    )
    if not rows:
        return []
    current = json.loads(current_evidence(database, event_id))
    return [
        _disposition(row, attach_snapshot=age < _MAX_DISPOSITION_SNAPSHOTS, current=current)
        for age, row in enumerate(rows)
    ]


def _disposition(
    row: dict[str, Any], *, attach_snapshot: bool, current: dict[str, Any]
) -> DispositionRecord:
    """比對一律使用儲存的快照，與回應是否附上無關。"""
    stored: str | None = row["evidence_json"]
    # 本來就沒有快照的舊紀錄不可標為省略，否則會讓人以為有快照可查
    omitted = stored is not None and not attach_snapshot
    return DispositionRecord.model_validate(
        {
            **row,
            "evidence_json": None if omitted else stored,
            "evidence_json_omitted": omitted,
            "evidence_changed": _evidence_changed(stored, current),
        }
    )


def _evidence_changed(stored: str | None, current: dict[str, Any]) -> bool | None:
    """比對解析後的內容而非字串，序列化寫法與浮點末位差異不算變更。"""
    if stored is None:
        return None
    snapshot = json.loads(stored)
    if snapshot.get("version") != EVIDENCE_VERSION:
        return None
    return not _same_evidence(snapshot, current)


def _same_evidence(stored: object, current: object) -> bool:
    if isinstance(stored, dict) and isinstance(current, dict):
        return stored.keys() == current.keys() and all(
            _same_evidence(value, current[key]) for key, value in stored.items()
        )
    if isinstance(stored, list) and isinstance(current, list):
        return len(stored) == len(current) and all(map(_same_evidence, stored, current))
    if isinstance(stored, float) and _is_number(current):
        return _close(stored, current)
    if isinstance(current, float) and _is_number(stored):
        return _close(stored, current)
    # 型別一併比對，true 才不會等同於 1
    return type(stored) is type(current) and stored == current


def _is_number(value: object) -> TypeGuard[float]:
    # 比對確切型別而非 isinstance：bool 是 int 的子類別，不可視為數值
    return type(value) in (int, float)


def _close(stored: float, current: float) -> bool:
    return math.isclose(
        stored,
        current,
        rel_tol=_EVIDENCE_FLOAT_TOLERANCE,
        abs_tol=_EVIDENCE_FLOAT_TOLERANCE,
    )
