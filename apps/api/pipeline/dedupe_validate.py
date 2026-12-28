"""Dedupe & Validate：以（來源, 內容雜湊）去重，合格者入型別表，其餘隔離。"""

import json
from typing import Any

from api.db import Database
from api.pipeline.config import PipelineConfig
from api.pipeline.messages import StageCounts
from api.pipeline.queries import count_rows, require_landed_batch
from api.pipeline.timeutil import now_text
from api.pipeline.validation import Reason, find_reasons

_COUNT_NORMALIZED = "SELECT COUNT(*) AS total FROM normalized_messages WHERE batch_id = ?"
_COUNT_KEYS = "SELECT COUNT(*) AS total FROM deduped_messages WHERE batch_id = ?"
_COUNT_VALID = (
    "SELECT COUNT(*) AS total FROM deduped_messages"
    " WHERE batch_id = ? AND validation_status = 'valid'"
)

_COMMON_COLUMNS = ("raw_id", "batch_id", "station_id", "event_time", "event_time_ms")
_CORRECTION_COLUMNS = ("clock_offset_ms", "late_arrival")

# 來源 → (型別表, 取自 payload 的欄位 {資料表欄名: 統一欄位名})
_TYPED_TABLES: dict[str, tuple[str, dict[str, str]]] = {
    "ais": (
        "ais_positions",
        {name: name for name in ("mmsi", "lat", "lon", "sog", "cog", "ship_type")},
    ),
    "rf": (
        "rf_detections",
        {
            name: name
            for name in (
                "detection_id",
                "freq_mhz",
                "signal_strength_dbm",
                "lat",
                "lon",
                "position_uncertainty_m",
                "fingerprint_id",
            )
        },
    ),
    "heartbeat": (
        "station_heartbeats",
        {
            "status": "status",
            "reported_clock_offset_ms": "clock_offset_ms",
            "buffered_records": "buffered_records",
        },
    ),
}
_FLOAT_COLUMNS = {
    "lat",
    "lon",
    "sog",
    "cog",
    "freq_mhz",
    "signal_strength_dbm",
    "position_uncertainty_m",
}


def dedupe_and_validate_batch(
    database: Database, batch_id: str, config: PipelineConfig
) -> StageCounts:
    with database.transaction():
        require_landed_batch(database, batch_id)
        keys_before = count_rows(database, _COUNT_KEYS, batch_id)
        _claim_keys(database, batch_id)
        kept = database.fetch_all(
            "SELECT n.*, r.received_at, d.validation_status FROM deduped_messages d"
            " JOIN normalized_messages n ON n.raw_id = d.raw_id"
            " JOIN raw_messages r ON r.raw_id = d.raw_id"
            " WHERE d.batch_id = ? ORDER BY n.raw_id",
            (batch_id,),
        )
        valid: list[tuple[dict[str, Any], dict[str, Any]]] = []
        invalid: list[tuple[dict[str, Any], list[Reason]]] = []
        for row in kept:
            fields = json.loads(row["fields_json"])
            reasons = find_reasons(
                row["source"],
                fields,
                row["normalize_error"],
                config,
                received_at=row["received_at"],
                arrival_lag_ms=row["arrival_lag_ms"],
            )
            if reasons:
                invalid.append((row, reasons))
            else:
                valid.append((row, fields))
        # 重跑時判定可能改變：同一交易內先移出另一側，確保兩邊不會同時存在
        _write_valid(database, batch_id, valid)
        _write_quarantine(database, batch_id, invalid)
        _set_status(database, [row for row, _ in valid], "valid")
        _set_status(database, [row for row, _ in invalid], "quarantined")
        counts = StageCounts(
            input_count=count_rows(database, _COUNT_NORMALIZED, batch_id),
            output_count=count_rows(database, _COUNT_VALID, batch_id),
            new_count=count_rows(database, _COUNT_KEYS, batch_id) - keys_before,
        )
    return counts


def _claim_keys(database: Database, batch_id: str) -> None:
    """每個鍵保留批次內最早收到的一筆；先前批次已持有的鍵不搶。"""
    rows = database.fetch_all(
        "SELECT n.source, n.content_hash, n.raw_id FROM normalized_messages n"
        " JOIN raw_messages r ON r.raw_id = n.raw_id"
        " WHERE n.batch_id = ? ORDER BY r.received_at, r.seq",
        (batch_id,),
    )
    first: dict[tuple[str, str], str] = {}
    for row in rows:
        first.setdefault((row["source"], row["content_hash"]), row["raw_id"])
    database.execute_many(
        "INSERT INTO deduped_messages"
        " (source, content_hash, raw_id, batch_id, validation_status)"
        # 暫定值，同一交易內即由驗證結果覆寫
        " VALUES (?, ?, ?, ?, 'valid') ON CONFLICT (source, content_hash) DO NOTHING",
        [(source, digest, raw_id, batch_id) for (source, digest), raw_id in first.items()],
    )


def _existing_ids(database: Database, table: str, batch_id: str) -> set[str]:
    """一次查出批次已寫入的列，只對需要搬移者下刪除指令，避免數萬次落空的 DELETE。"""
    rows = database.fetch_all(f"SELECT raw_id FROM {table} WHERE batch_id = ?", (batch_id,))
    return {row["raw_id"] for row in rows}


def _write_valid(
    database: Database,
    batch_id: str,
    valid: list[tuple[dict[str, Any], dict[str, Any]]],
) -> None:
    quarantined = _existing_ids(database, "quarantine", batch_id)
    ids = [(row["raw_id"],) for row, _ in valid if row["raw_id"] in quarantined]
    database.execute_many("DELETE FROM quarantine_reasons WHERE raw_id = ?", ids)
    database.execute_many("DELETE FROM quarantine WHERE raw_id = ?", ids)
    for source, (table, payload_columns) in _TYPED_TABLES.items():
        columns = (*_COMMON_COLUMNS, *payload_columns, *_CORRECTION_COLUMNS)
        sql = (
            f"INSERT INTO {table} ({', '.join(columns)})"
            f" VALUES ({', '.join('?' for _ in columns)})"
            " ON CONFLICT (raw_id) DO UPDATE SET "
            + ", ".join(f"{column} = excluded.{column}" for column in columns[1:])
        )
        database.execute_many(
            sql,
            [
                _typed_row(row, fields, payload_columns)
                for row, fields in valid
                if row["source"] == source
            ],
        )


def _typed_row(
    row: dict[str, Any], fields: dict[str, Any], payload_columns: dict[str, str]
) -> tuple[object, ...]:
    values: list[object] = [row[name] for name in _COMMON_COLUMNS]
    for column, field in payload_columns.items():
        value = fields.get(field)
        values.append(float(value) if column in _FLOAT_COLUMNS else value)
    values.extend(row[name] for name in _CORRECTION_COLUMNS)
    return tuple(values)


def _write_quarantine(
    database: Database,
    batch_id: str,
    invalid: list[tuple[dict[str, Any], list[Reason]]],
) -> None:
    for table, _ in _TYPED_TABLES.values():
        typed = _existing_ids(database, table, batch_id)
        moved = [(row["raw_id"],) for row, _ in invalid if row["raw_id"] in typed]
        database.execute_many(f"DELETE FROM {table} WHERE raw_id = ?", moved)
    quarantined = _existing_ids(database, "quarantine", batch_id)
    database.execute_many(
        "DELETE FROM quarantine_reasons WHERE raw_id = ?",
        [(row["raw_id"],) for row, _ in invalid if row["raw_id"] in quarantined],
    )
    quarantined_at = now_text()
    # 已隔離者保留首次隔離時間
    database.execute_many(
        "INSERT INTO quarantine (raw_id, batch_id, source, content_hash, quarantined_at)"
        " VALUES (?, ?, ?, ?, ?) ON CONFLICT (raw_id) DO NOTHING",
        [
            (row["raw_id"], row["batch_id"], row["source"], row["content_hash"], quarantined_at)
            for row, _ in invalid
        ],
    )
    database.execute_many(
        "INSERT INTO quarantine_reasons (raw_id, reason, field) VALUES (?, ?, ?)",
        [(row["raw_id"], reason, field) for row, reasons in invalid for reason, field in reasons],
    )


def _set_status(database: Database, rows: list[dict[str, Any]], status: str) -> None:
    database.execute_many(
        "UPDATE deduped_messages SET validation_status = ? WHERE raw_id = ?",
        [(status, row["raw_id"]) for row in rows if row["validation_status"] != status],
    )
