"""品質統計：僅由資料庫查詢計算單一批次檔的筆數、成員與收支平衡。

去重儲存是跨批次共用的，但報告描述的是「這個批次檔」，因此一律由本批次的
raw_messages 出發：逐筆屬性看本批次自己最早的收件，隔離與有效則依內容雜湊
查保留筆（不論它屬於哪個批次）。
"""

import json
from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal

from api.db import Database
from api.pipeline.messages import SOURCES
from api.pipeline.events import EVENT_TYPES, EventType
from api.pipeline.queries import (
    StagePrerequisiteError,
    in_batch_content,
    require_stages_current,
    stale_rf_message,
    stale_rf_owner,
)
from api.pipeline.station_episodes import station_owners

METRICS = (
    "received",
    "unique",
    "duplicate",
    "late_arrival",
    "missing_value",
    "quarantined",
    "time_corrected",
    "format_normalized",
    "valid",
)

_STAGES = ("landing", "normalize", "dedupe_validate")
_CORRELATION_STAGES = ("normalize", "dedupe_validate", "enrich_correlate", "serve")
_LEVELS = ("high", "medium", "low")
_TYPED_TABLES = {
    "ais": "ais_positions",
    "rf": "rf_detections",
    "heartbeat": "station_heartbeats",
}
# 保留筆以（來源, 雜湊）對應，才能涵蓋由其他批次持有的鍵
_KEPT = (
    " FROM raw_messages r JOIN deduped_messages d"
    " ON d.source = r.source AND d.content_hash = r.content_hash"
)
# 真實 AIS-only 批次不含 RF 偵測與站台心跳來源（避免於 pipeline 內反向匯入 simulator）
_UNAVAILABLE_LIVE_EVENT_TYPES: tuple[EventType, ...] = (
    "dark_target",
    "ais_gap",
    "station_degraded",
)


@dataclass(frozen=True)
class AppliedCorrection:
    station_id: str
    offset_ms: int


@dataclass(frozen=True)
class SourceQuality:
    """members 以內容雜湊計次；duplicate 的次數即多出的份數。"""

    received: int
    members: dict[str, Counter[str]]
    # 只含時間校正成員（以內容雜湊為鍵）：筆數與成員相符時仍可能校正錯量。
    # 值取自本批次自己的收件，可能與保留筆（由其他批次持有時）的校正不同
    corrections: dict[str, AppliedCorrection]

    @property
    def counts(self) -> dict[str, int]:
        return {
            "received": self.received,
            **{
                metric: self.members[metric].total()
                for metric in METRICS
                if metric != "received"
            },
        }

    @property
    def balanced(self) -> bool:
        counts = self.counts
        return counts["received"] == (
            counts["duplicate"] + counts["valid"] + counts["quarantined"]
        )


@dataclass(frozen=True)
class BatchQuality:
    batch_id: str
    content_sha256: str
    sources: dict[str, SourceQuality]
    correlation: dict[str, Any]
    data_mode: Literal["synthetic", "live"] = "synthetic"
    rf_available: bool = True
    unavailable_event_types: tuple[EventType, ...] = ()
    stale_count: int = 0
    expired_count: int = 0

    def to_report(self) -> dict[str, Any]:
        sources = {
            source: {**quality.counts, "balanced": quality.balanced}
            for source, quality in self.sources.items()
        }
        total: dict[str, Any] = {
            metric: sum(entry[metric] for entry in sources.values()) for metric in METRICS
        }
        total["balanced"] = all(entry["balanced"] for entry in sources.values())
        return {
            "batch_id": self.batch_id,
            "content_sha256": self.content_sha256,
            "synthetic": self.data_mode == "synthetic",
            "data_mode": self.data_mode,
            "rf_available": self.rf_available,
            "unavailable_event_types": list(self.unavailable_event_types),
            "stale_count": self.stale_count,
            "expired_count": self.expired_count,
            "sources": sources,
            "total": total,
            "correlation": self.correlation,
        }


def _measure_ais_provenance(
    database: Database, batch_id: str
) -> tuple[Literal["synthetic", "live"], int, int]:
    """依本批次唯一 AIS 原始訊息 payload 判斷資料模式與時效等級分布。"""
    rows = database.fetch_all(
        "SELECT content_hash, payload FROM raw_messages"
        " WHERE batch_id = ? AND source = 'ais' ORDER BY received_at, seq",
        (batch_id,),
    )
    seen_hashes: set[str] = set()
    is_live = False
    stale_count = 0
    expired_count = 0
    for row in rows:
        content_hash = row["content_hash"]
        if content_hash in seen_hashes:
            continue
        seen_hashes.add(content_hash)
        try:
            document = json.loads(row["payload"])
        except (ValueError, RecursionError):
            continue
        if not isinstance(document, dict):
            continue
        ais_source = document.get("ais_source")
        if (
            isinstance(ais_source, str)
            and ais_source.strip()
            and ais_source.strip() != "synthetic"
        ):
            is_live = True
        staleness_level = document.get("staleness_level")
        if staleness_level == "stale":
            stale_count += 1
        elif staleness_level == "expired":
            expired_count += 1
    data_mode: Literal["synthetic", "live"] = "live" if is_live else "synthetic"
    return data_mode, stale_count, expired_count


def measure_batch(database: Database, batch_id: str) -> BatchQuality:
    # 在同一快照內讀取，避免統計到一半時資料被重跑改寫；唯讀故不阻擋寫入鎖的取得
    with database.snapshot():
        content_sha256 = _require_batch(database, batch_id)
        require_stages_current(database, batch_id, _STAGES)
        sources = {source: _measure_source(database, batch_id, source) for source in SOURCES}
        correlation = _measure_correlation(database, batch_id)
        data_mode, stale_count, expired_count = _measure_ais_provenance(database, batch_id)
    rf_available = (sources["rf"].received > 0) or (data_mode == "synthetic")
    unavailable_event_types: tuple[EventType, ...] = (
        _UNAVAILABLE_LIVE_EVENT_TYPES if (data_mode == "live" and not rf_available) else ()
    )
    return BatchQuality(
        batch_id=batch_id,
        content_sha256=content_sha256,
        sources=sources,
        correlation=correlation,
        data_mode=data_mode,
        rf_available=rf_available,
        unavailable_event_types=unavailable_event_types,
        stale_count=stale_count,
        expired_count=expired_count,
    )


def _require_batch(database: Database, batch_id: str) -> str:
    rows = database.fetch_all(
        "SELECT content_sha256 FROM ingest_batches WHERE batch_id = ?", (batch_id,)
    )
    if not rows:
        raise LookupError(f"找不到批次 {batch_id}，請確認批次代號或先執行管線")
    return str(rows[0]["content_sha256"])


def _measure_source(database: Database, batch_id: str, source: str) -> SourceQuality:
    receipts = database.fetch_all(
        "SELECT r.content_hash, n.late_arrival, n.clock_offset_ms, n.format_normalized,"
        " n.station_id"
        " FROM raw_messages r LEFT JOIN normalized_messages n ON n.raw_id = r.raw_id"
        " WHERE r.batch_id = ? AND r.source = ? ORDER BY r.received_at, r.seq",
        (batch_id, source),
    )
    own: dict[str, dict[str, Any]] = {}
    for row in receipts:
        own.setdefault(row["content_hash"], row)
    copies = Counter(row["content_hash"] for row in receipts)
    quarantine_rows = database.fetch_all(
        "SELECT DISTINCT r.content_hash, reason.reason"
        + _KEPT
        + " JOIN quarantine q ON q.raw_id = d.raw_id"
        " LEFT JOIN quarantine_reasons reason ON reason.raw_id = q.raw_id"
        " WHERE r.batch_id = ? AND r.source = ?",
        (batch_id, source),
    )
    valid_rows = database.fetch_all(
        "SELECT DISTINCT r.content_hash"
        + _KEPT
        + f" JOIN {_TYPED_TABLES[source]} typed ON typed.raw_id = d.raw_id"
        " WHERE r.batch_id = ? AND r.source = ?",
        (batch_id, source),
    )
    corrections = {
        content_hash: AppliedCorrection(str(row["station_id"]), int(row["clock_offset_ms"]))
        for content_hash, row in own.items()
        if row["clock_offset_ms"] not in (None, 0)
    }
    members = {
        "unique": Counter(own.keys()),
        "duplicate": copies - Counter(own.keys()),
        "late_arrival": Counter(h for h, row in own.items() if row["late_arrival"] == 1),
        "missing_value": Counter(
            {row["content_hash"] for row in quarantine_rows if row["reason"] == "missing_value"}
        ),
        "quarantined": Counter({row["content_hash"] for row in quarantine_rows}),
        "time_corrected": Counter(corrections.keys()),
        "format_normalized": Counter(h for h, row in own.items() if row["format_normalized"] == 1),
        "valid": Counter(row["content_hash"] for row in valid_rows),
    }
    return SourceQuality(received=len(receipts), members=members, corrections=corrections)


def _measure_correlation(database: Database, batch_id: str) -> dict[str, Any]:
    try:
        require_stages_current(database, batch_id, _CORRELATION_STAGES)
    except RuntimeError as error:
        return _not_available(str(error).removesuffix("，無法產生品質報告"))
    owner = stale_rf_owner(database, batch_id)
    if owner is not None:
        return _not_available(stale_rf_message(owner))
    rows = database.fetch_all(
        "SELECT c.status, c.confidence_level FROM rf_detections d"
        " JOIN correlations c ON c.kind = 'rf_ais'"
        " AND c.anchor_raw_id = d.raw_id AND c.is_current = 1"
        f" WHERE {in_batch_content('d.raw_id')}",
        (batch_id,),
    )
    station_reason = _stale_station_reason(database, batch_id)
    if station_reason is not None:
        return _not_available(station_reason)
    statuses = Counter(row["status"] for row in rows)
    levels = Counter(row["confidence_level"] for row in rows)
    events = database.fetch_all(
        "SELECT event_type, COUNT(*) AS total FROM events"
        f" WHERE is_current = 1 AND {in_batch_content('anchor_raw_id')} GROUP BY event_type",
        (batch_id,),
    )
    totals = {row["event_type"]: row["total"] for row in events}
    return {
        "status": "available",
        # 沒有可評估的偵測時以 null 表示，填 0 或 1 會被誤讀為實際成功率
        "success_rate": statuses["matched"] / len(rows) if rows else None,
        "evaluated": len(rows),
        "matched": statuses["matched"],
        "unmatched": statuses["unmatched"],
        "levels": {level: levels[level] for level in _LEVELS},
        "events": {event_type: totals.get(event_type, 0) for event_type in EVENT_TYPES},
        "reason": None,
    }


def _stale_station_reason(database: Database, batch_id: str) -> str | None:
    """回傳站台事件數量不可信的原因；None 代表各持有批次的站台處理皆為現行。

    非 online 心跳由持有批次寫入關聯與事件，故持有批次的階段須全部成功且順序正確：
    只重跑 enrich_correlate 而未重跑 serve 時，事件尚未產生。升級後未重跑的資料庫
    階段紀錄仍顯示成功，因此另外要求持有批次至少有一筆現行站台關聯。

    已知限制：持有批次 A 僅重跑 dedupe_validate 就把共用的異常心跳全部隔離時，
    它們不再列入檢查，但 A 先前的站台事件在重跑 serve 前仍為現行，
    內容重疊的批次仍會計入（AIS 與 RF 事件亦同）。
    """
    for station_owner in station_owners(database, batch_id):
        owner = station_owner.batch_id
        # 先檢查階段：斷點可能早於 enrich_correlate，此時直接建議執行它會再次失敗
        try:
            require_stages_current(database, owner, _CORRELATION_STAGES)
        except StagePrerequisiteError as error:
            detail = str(error).removesuffix("，無法產生品質報告")
            return f"批次 {owner} 的站台事件尚未完成現行處理（{detail}），之後依序重跑至 serve 階段"
        if not station_owner.correlated:
            return (
                f"批次 {owner} 持有的非 online 心跳缺少現行站台關聯，"
                f"請對批次 {owner} 依序執行 enrich_correlate 與 serve"
            )
    return None


def _not_available(reason: str) -> dict[str, Any]:
    return {"status": "not_available", "success_rate": None, "reason": reason}
