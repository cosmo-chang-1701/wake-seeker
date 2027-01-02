"""將標準化 AisBatch 橋接為既有五階段管線的 RawBatch（raw_messages.source 固定為 'ais'）。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime

from api.ais_sources.models import AisBatch, ensure_utc
from api.ais_sources.staleness import (
    DEFAULT_STALENESS_THRESHOLDS,
    StalenessThresholds,
    evaluate_batch_staleness,
    filter_situational_records,
)
from api.pipeline.messages import RawBatch, RawMessage, is_storable_text


@dataclass(frozen=True)
class BridgeResult:
    """橋接轉換結果與時效／阻擋摘要，供管線與稽核檢視。"""

    raw_batch: RawBatch
    total_input: int
    live_count: int
    stale_count: int
    expired_count: int
    skipped_invalid: int
    frozen_snapshot: bool
    attributions: tuple[str, ...]


def _format_platform_time(moment: datetime) -> str:
    """轉為管線信封要求的 YYYY-MM-DDTHH:MM:SS.mmmZ UTC 時間格式。"""
    utc = ensure_utc(moment)
    return (
        f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}T"
        f"{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}."
        f"{utc.microsecond // 1000:03d}Z"
    )


def _format_position_timestamp(moment: datetime) -> str:
    """整秒保留標準 ISO-8601 Z 格式；含毫秒時輸出三位毫秒避免精度遺失。"""
    utc = ensure_utc(moment)
    if utc.microsecond == 0:
        return (
            f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}T"
            f"{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}Z"
        )
    return _format_platform_time(utc)


def _split_attributions(raw_attribution: str) -> tuple[str, ...]:
    unique: list[str] = []
    for segment in raw_attribution.split(" | "):
        cleaned = segment.strip()
        if cleaned and cleaned not in unique:
            unique.append(cleaned)
    return tuple(unique)


def _build_raw_batch(messages: list[RawMessage], source_name: str) -> RawBatch:
    """計算與 parse_batch 一致的確定性內容雜湊與 batch_id。"""
    lines = [
        json.dumps(
            {
                "source": message.source,
                "received_at": message.received_at,
                "payload": message.payload,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        for message in messages
    ]
    content = ("\n".join(lines) + "\n").encode("utf-8") if lines else b""
    digest = hashlib.sha256(content).hexdigest()
    return RawBatch(
        batch_id=f"batch-{digest[:16]}",
        content_sha256=digest,
        source_name=source_name,
        messages=messages,
    )


def ais_batch_to_raw_batch(
    batch: AisBatch,
    *,
    now: datetime,
    source_name: str,
    thresholds: StalenessThresholds = DEFAULT_STALENESS_THRESHOLDS,
    include_expired: bool = False,
) -> BridgeResult:
    """依時效與冷凍快照閘門轉換 AisBatch 為管線 RawBatch。

    - raw_messages.source 嚴格維持 "ais"，不更動既有列舉契約。
    - sog/cog 缺失時維持 None，絕不偽造 0.0，交由 dedupe_validate 誠實隔離為 missing_value。
    - 若整批判定為 frozen_snapshot，回傳空 messages 並標記 frozen_snapshot=True。
    """
    now_utc = ensure_utc(now)
    report = evaluate_batch_staleness(batch, now=now_utc, thresholds=thresholds)
    attributions = _split_attributions(batch.metadata.attribution)

    if report.is_frozen_snapshot:
        return BridgeResult(
            raw_batch=_build_raw_batch([], source_name),
            total_input=report.total_records,
            live_count=report.live_count,
            stale_count=report.stale_count,
            expired_count=report.expired_count,
            skipped_invalid=0,
            frozen_snapshot=True,
            attributions=attributions,
        )

    allowed_ids = (
        {id(record) for record in batch.records}
        if include_expired
        else {
            id(record)
            for record in filter_situational_records(
                batch, now=now_utc, thresholds=thresholds
            )
        }
    )

    messages: list[RawMessage] = []
    skipped_invalid = 0
    for record, rec_status in zip(batch.records, report.record_statuses, strict=True):
        if id(record) not in allowed_ids:
            continue
        payload_dict = {
            "mmsi": record.mmsi,
            "timestamp": _format_position_timestamp(record.position_at),
            "lat": record.lat,
            "lon": record.lon,
            "sog": record.sog,
            "cog": record.cog,
            "ship_type": record.ship_type or "unknown",
            "station_id": record.station or record.source,
            "ais_source": record.source,
            "station": record.station,
            "position_at": _format_position_timestamp(record.position_at),
            "age_s": round(rec_status.age_s, 3),
            "staleness_level": rec_status.level,
            "vessel_name": record.name,
        }
        payload_json = json.dumps(
            payload_dict,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        received_at = _format_platform_time(record.received_at)
        if not is_storable_text(payload_json) or not is_storable_text(received_at):
            skipped_invalid += 1
            continue
        messages.append(
            RawMessage(
                source="ais",
                received_at=received_at,
                payload=payload_json,
            )
        )

    return BridgeResult(
        raw_batch=_build_raw_batch(messages, source_name),
        total_input=report.total_records,
        live_count=report.live_count,
        stale_count=report.stale_count,
        expired_count=report.expired_count,
        skipped_invalid=skipped_invalid,
        frozen_snapshot=False,
        attributions=attributions,
    )
