"""品質統計：僅由資料庫查詢計算單一批次檔的筆數、成員與收支平衡。

去重儲存是跨批次共用的，但報告描述的是「這個批次檔」，因此一律由本批次的
raw_messages 出發：逐筆屬性看本批次自己最早的收件，隔離與有效則依內容雜湊
查保留筆（不論它屬於哪個批次）。
"""

from collections import Counter
from dataclasses import dataclass
from typing import Any

from api.db import Database
from api.pipeline.messages import SOURCES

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


@dataclass(frozen=True)
class SourceQuality:
    """members 以內容雜湊計次；duplicate 的次數即多出的份數。"""

    received: int
    members: dict[str, Counter[str]]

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
            "synthetic": True,
            "sources": sources,
            "total": total,
            "correlation": _correlation_placeholder(),
        }


def measure_batch(database: Database, batch_id: str) -> BatchQuality:
    # 同一交易內讀取，避免統計到一半時資料被重跑改寫
    with database.transaction():
        content_sha256 = _require_batch(database, batch_id)
        _require_complete_runs(database, batch_id)
        sources = {source: _measure_source(database, batch_id, source) for source in SOURCES}
    return BatchQuality(batch_id=batch_id, content_sha256=content_sha256, sources=sources)


def _require_batch(database: Database, batch_id: str) -> str:
    rows = database.fetch_all(
        "SELECT content_sha256 FROM ingest_batches WHERE batch_id = ?", (batch_id,)
    )
    if not rows:
        raise LookupError(f"找不到批次 {batch_id}，請確認批次代號或先執行管線")
    return str(rows[0]["content_sha256"])


def _require_complete_runs(database: Database, batch_id: str) -> None:
    """階段未成功或下游尚未跟上時，資料表內容不代表一次完整處理的結果。"""
    rows = database.fetch_all(
        "SELECT stage, run_seq, status FROM pipeline_runs WHERE batch_id = ? ORDER BY run_seq",
        (batch_id,),
    )
    latest = {row["stage"]: row for row in rows}
    for stage in _STAGES:
        if stage not in latest:
            raise RuntimeError(f"批次 {batch_id} 尚未執行 {stage} 階段，無法產生品質報告")
        if latest[stage]["status"] != "success":
            raise RuntimeError(
                f"批次 {batch_id} 最近一次 {stage} 階段失敗，請重跑成功後再產生品質報告"
            )
    if latest["normalize"]["run_seq"] > latest["dedupe_validate"]["run_seq"]:
        raise RuntimeError(
            f"批次 {batch_id} 在最近一次 dedupe_validate 之後重跑過 normalize，"
            "請先重跑 dedupe_validate"
        )


def _measure_source(database: Database, batch_id: str, source: str) -> SourceQuality:
    receipts = database.fetch_all(
        "SELECT r.content_hash, n.late_arrival, n.clock_offset_ms, n.format_normalized"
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
    members = {
        "unique": Counter(own.keys()),
        "duplicate": copies - Counter(own.keys()),
        "late_arrival": Counter(h for h, row in own.items() if row["late_arrival"] == 1),
        "missing_value": Counter(
            {row["content_hash"] for row in quarantine_rows if row["reason"] == "missing_value"}
        ),
        "quarantined": Counter({row["content_hash"] for row in quarantine_rows}),
        "time_corrected": Counter(
            h for h, row in own.items() if row["clock_offset_ms"] not in (None, 0)
        ),
        "format_normalized": Counter(h for h, row in own.items() if row["format_normalized"] == 1),
        "valid": Counter(row["content_hash"] for row in valid_rows),
    }
    return SourceQuality(received=len(receipts), members=members)


def _correlation_placeholder() -> dict[str, Any]:
    # 尚無關聯結果時以 null 表示，填 0 或 1 會被誤讀為實際成功率
    return {
        "status": "not_available",
        "success_rate": None,
        "reason": "RF 與 AIS 關聯屬 M2 範圍，目前尚無關聯成功率",
    }
