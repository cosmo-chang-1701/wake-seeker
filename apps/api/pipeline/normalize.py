"""Normalize：統一欄位名稱、座標精度與時間，並依站點心跳校正時鐘偏移。"""

import json
import math
from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from api.db import Database
from api.pipeline.config import PipelineConfig
from api.pipeline.messages import StageCounts, is_storable_text
from api.pipeline.queries import count_rows, require_landed_batch
from api.pipeline.timeutil import (
    format_ms,
    is_canonical_timestamp,
    is_representable,
    parse_iso_ms,
    parse_timestamp_ms,
)
from api.pipeline.validation import find_reasons

# 各來源的 payload 欄位 → 統一名稱；event 在本系統專指告警，故 RF 的 event_id 改名
FIELD_NAMES: dict[str, dict[str, str]] = {
    "ais": {
        name: name
        for name in ("mmsi", "timestamp", "lat", "lon", "sog", "cog", "ship_type", "station_id")
    },
    "rf": {
        "event_id": "detection_id",
        "timestamp": "timestamp",
        "station_id": "station_id",
        "freq_mhz": "freq_mhz",
        "signal_strength_dbm": "signal_strength_dbm",
        "estimated_lat": "lat",
        "estimated_lon": "lon",
        "position_uncertainty_m": "position_uncertainty_m",
        "fingerprint_id": "fingerprint_id",
    },
    "heartbeat": {
        name: name
        for name in ("station_id", "timestamp", "status", "clock_offset_ms", "buffered_records")
    },
}
_COORDINATES = ("lat", "lon")

_COUNT_RAW = "SELECT COUNT(*) AS total FROM raw_messages WHERE batch_id = ?"
_COUNT_NORMALIZED = "SELECT COUNT(*) AS total FROM normalized_messages WHERE batch_id = ?"
# 本批次心跳內容中已有保留筆者，取該筆的接收時間；去重階段即以它判定。
# 不讀儲存的 validation_status：它可能依舊設定寫成。
# 仍有一項順序相依：另一批次已 Landing 但尚未認領鍵值時，本批次只能依自身最早收件判定；
# 若其後由對方認領且結論不同，重跑本批次即一致。
_OWNER_RECEIPTS = (
    "SELECT d.content_hash, o.received_at FROM deduped_messages d"
    " JOIN raw_messages o ON o.raw_id = d.raw_id"
    " WHERE d.source = 'heartbeat' AND d.content_hash IN"
    " (SELECT content_hash FROM raw_messages WHERE batch_id = ? AND source = 'heartbeat')"
)

_COLUMNS = (
    "raw_id",
    "batch_id",
    "source",
    "content_hash",
    "station_id",
    "reported_time",
    "event_time",
    "event_time_ms",
    "clock_offset_ms",
    "clock_heartbeat_raw_id",
    "arrival_lag_ms",
    "late_arrival",
    "format_normalized",
    "fields_json",
    "normalize_error",
)
_UPSERT = (
    f"INSERT INTO normalized_messages ({', '.join(_COLUMNS)})"
    f" VALUES ({', '.join('?' for _ in _COLUMNS)})"
    " ON CONFLICT (raw_id) DO UPDATE SET "
    + ", ".join(f"{column} = excluded.{column}" for column in _COLUMNS[1:])
)


@dataclass(frozen=True)
class _Parsed:
    """單筆收件解析後、尚未做時鐘校正的內容。"""

    raw_id: str
    seq: int
    source: str
    received_at: str
    content_hash: str
    fields: dict[str, Any]
    station_id: str | None
    reported_ms: int | None
    format_normalized: bool
    error: str | None


@dataclass(frozen=True)
class _Correction:
    offset_ms: int
    heartbeat_raw_id: str | None


@dataclass(frozen=True)
class _StationClock:
    """單一站點的心跳，依回報時間遞增排列，每個時間點僅留一筆。"""

    reported_ms: list[int]
    corrections: list[_Correction]


_NO_CORRECTION = _Correction(offset_ms=0, heartbeat_raw_id=None)


def normalize_batch(database: Database, batch_id: str, config: PipelineConfig) -> StageCounts:
    with database.transaction():
        require_landed_batch(database, batch_id)
        before = count_rows(database, _COUNT_NORMALIZED, batch_id)
        raw_rows = database.fetch_all(
            "SELECT raw_id, seq, source, received_at, content_hash, payload"
            " FROM raw_messages WHERE batch_id = ? ORDER BY seq",
            (batch_id,),
        )
        parsed = [_parse(row, config) for row in raw_rows]
        owner_receipts = {
            row["content_hash"]: row["received_at"]
            for row in database.fetch_all(_OWNER_RECEIPTS, (batch_id,))
        }
        offsets = _trusted_offsets(parsed, owner_receipts, config)
        clocks = _station_clocks(parsed, offsets)
        database.execute_many(
            _UPSERT,
            [_normalized_row(batch_id, item, clocks, offsets, config) for item in parsed],
        )
        after = count_rows(database, _COUNT_NORMALIZED, batch_id)
        input_count = count_rows(database, _COUNT_RAW, batch_id)
    return StageCounts(input_count=input_count, output_count=after, new_count=after - before)


def _load_object(payload: str) -> dict[str, Any] | None:
    def reject_constant(name: str) -> None:
        # NaN 與 Infinity 並非合法 JSON
        raise ValueError(name)

    try:
        document = json.loads(payload, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        return None
    return document if isinstance(document, dict) else None


def _round_coordinates(fields: dict[str, Any], decimals: int) -> bool:
    """就地統一座標精度，回傳是否有任何座標因此改變。"""
    changed = False
    for name in _COORDINATES:
        value = fields.get(name)
        if isinstance(value, float) and math.isfinite(value):
            rounded = round(value, decimals)
            changed = changed or rounded != value
            fields[name] = rounded
    return changed


def _parse(row: dict[str, Any], config: PipelineConfig) -> _Parsed:
    document = _load_object(row["payload"])
    fields: dict[str, Any] = {}
    if document is not None:
        fields = {
            unified: document[original]
            for original, unified in FIELD_NAMES[row["source"]].items()
            if original in document
        }
    rounded = _round_coordinates(fields, config.coordinate_decimals)
    timestamp = fields.get("timestamp")
    reported_ms = parse_timestamp_ms(timestamp, config.epoch_milliseconds_threshold)
    reformatted = reported_ms is not None and not is_canonical_timestamp(timestamp)
    station = fields.get("station_id")
    return _Parsed(
        raw_id=row["raw_id"],
        seq=row["seq"],
        source=row["source"],
        received_at=row["received_at"],
        content_hash=row["content_hash"],
        fields=fields,
        station_id=station
        if isinstance(station, str) and station and is_storable_text(station)
        else None,
        reported_ms=reported_ms,
        format_normalized=reformatted or rounded,
        error="malformed_payload" if document is None else None,
    )


def _trusted_offsets(
    parsed: Iterable[_Parsed], owner_receipts: dict[str, str], config: PipelineConfig
) -> dict[str, int]:
    """raw_id → 偏移量，僅含可作為校時依據的心跳：已隔離或將被隔離者不得校正任何資料。"""
    heartbeats = sorted(
        (item for item in parsed if item.source == "heartbeat"),
        key=lambda item: (item.received_at, item.seq),
    )
    # 重複內容與去重階段一致：由保留筆的接收時間決定所有複本，尚無保留筆時取本批次最早收件
    earliest: dict[str, _Parsed] = {}
    for item in heartbeats:
        earliest.setdefault(item.content_hash, item)
    accepted = {
        content_hash
        for content_hash, item in earliest.items()
        if not find_reasons(
            item.source,
            item.fields,
            item.error,
            config,
            received_at=owner_receipts.get(content_hash, item.received_at),
            arrival_lag_ms=None,
        )
    }
    return {
        item.raw_id: item.fields["clock_offset_ms"]
        for item in heartbeats
        if item.content_hash in accepted
    }


def _station_clocks(
    parsed: Iterable[_Parsed], offsets: dict[str, int]
) -> dict[str, _StationClock]:
    heartbeats = [
        (item.station_id, item.reported_ms, item.received_at, item.seq, offset, item.raw_id)
        for item in parsed
        if (offset := offsets.get(item.raw_id)) is not None
        and item.station_id is not None
        and item.reported_ms is not None
    ]
    clocks: dict[str, _StationClock] = {}
    # 心跳本身也會重複上傳，同一回報時間固定取最早收到的一筆，重跑結果才穩定
    for station_id, reported_ms, _, _, offset, raw_id in sorted(heartbeats):
        clock = clocks.setdefault(station_id, _StationClock([], []))
        if not clock.reported_ms or clock.reported_ms[-1] != reported_ms:
            clock.reported_ms.append(reported_ms)
            clock.corrections.append(_Correction(offset, raw_id))
    return clocks


def _correction_for(
    item: _Parsed, clocks: dict[str, _StationClock], own_offset: int | None
) -> _Correction:
    if item.reported_ms is None or item.station_id is None:
        return _NO_CORRECTION
    clock = clocks.get(item.station_id)
    candidates: list[_Correction] = []
    if clock is not None:
        # 心跳與訊息出自同一站台時鐘，故以未校正的回報時間比較
        index = bisect_right(clock.reported_ms, item.reported_ms)
        candidates = clock.corrections[:index][::-1]
    if own_offset is not None:
        # 心跳以自身偏移量校正；與代表筆一致時沿用代表筆的 raw_id
        same_time = bool(candidates) and candidates[0].offset_ms == own_offset
        own = candidates[0] if same_time else _Correction(own_offset, item.raw_id)
        candidates = [own, *candidates]
    # 時間落在可表示範圍邊緣時，校正後可能超出範圍；略過該偏移，不使整批失敗
    return next(
        (c for c in candidates if is_representable(item.reported_ms - c.offset_ms)),
        _NO_CORRECTION,
    )


def _normalized_row(
    batch_id: str,
    item: _Parsed,
    clocks: dict[str, _StationClock],
    offsets: dict[str, int],
    config: PipelineConfig,
) -> tuple[object, ...]:
    correction = _correction_for(item, clocks, offsets.get(item.raw_id))
    event_ms = None if item.reported_ms is None else item.reported_ms - correction.offset_ms
    received_ms = parse_iso_ms(item.received_at)
    lag_ms = None if event_ms is None or received_ms is None else received_ms - event_ms
    late = lag_ms is not None and lag_ms >= config.late_arrival_threshold_s * 1000
    return (
        item.raw_id,
        batch_id,
        item.source,
        item.content_hash,
        item.station_id,
        None if item.reported_ms is None else format_ms(item.reported_ms),
        None if event_ms is None else format_ms(event_ms),
        event_ms,
        correction.offset_ms,
        correction.heartbeat_raw_id,
        lag_ms,
        int(late),
        int(item.format_normalized),
        json.dumps(item.fields, sort_keys=True),
        item.error,
    )
