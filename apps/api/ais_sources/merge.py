"""多來源 AIS 批次合併與優先級去重（opt-in，供 AIS_MERGE_MODE=true 使用）。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from api.ais_sources.coverage import COVERAGE_PRIORITY, CoverageRegistry
from api.ais_sources.http_client import http_status_severity, join_attributions
from api.ais_sources.models import AisBatch, AisBatchMetadata, AisRecord

# 未登錄於覆蓋表的來源給予低於所有已知類型的優先序數值（數字越大越低）
_UNKNOWN_PRIORITY = max(COVERAGE_PRIORITY.values()) + 1


def _source_priority(source_name: str, registry: CoverageRegistry) -> int:
    declaration = registry.get(source_name)
    if declaration is None:
        return _UNKNOWN_PRIORITY
    return COVERAGE_PRIORITY[declaration.coverage_type]


def _winner_key(
    record: AisRecord,
    source_name: str,
    registry: CoverageRegistry,
) -> tuple[datetime, int, str, str]:
    """排序鍵值越大越優先：received_at 較新 > 覆蓋等級較高 > (source, station) 穩定打破平手。"""
    priority = _source_priority(record.source or source_name, registry)
    return (record.received_at, -priority, record.source, record.station or "")


def merge_batches(
    batches: Sequence[tuple[str, AisBatch]],
    registry: CoverageRegistry,
) -> AisBatch:
    """合併多個健康 AIS 來源批次並依 (mmsi, position_at) 去重，保留來源歸屬與最嚴重中繼狀態。"""
    selected: dict[tuple[str, datetime], tuple[tuple[datetime, int, str, str], AisRecord]] = {}
    contributing_sources: list[str] = []
    attributions: list[str] = []
    truncated = False
    worst_status: int | None = None
    retry_values: list[int] = []

    for source_name, batch in batches:
        if source_name not in contributing_sources:
            contributing_sources.append(source_name)
        truncated = truncated or batch.metadata.truncated
        if http_status_severity(batch.metadata.http_status) > http_status_severity(
            worst_status
        ):
            worst_status = batch.metadata.http_status
        if batch.metadata.retry_after_sec is not None:
            retry_values.append(batch.metadata.retry_after_sec)
        if batch.metadata.attribution.strip():
            attributions.append(batch.metadata.attribution)

        for record in batch.records:
            dedupe_key = (record.mmsi, record.position_at)
            candidate_key = _winner_key(record, source_name, registry)
            existing = selected.get(dedupe_key)
            if existing is None or candidate_key > existing[0]:
                selected[dedupe_key] = (candidate_key, record)

    merged_records = tuple(
        item[1]
        for _, item in sorted(selected.items(), key=lambda entry: entry[0])
    )
    joined_attribution = join_attributions(attributions)
    missing_sources = [
        name
        for name in contributing_sources
        if name.lower() not in joined_attribution.lower()
    ]
    if missing_sources:
        suffix = f"sources: {', '.join(missing_sources)}"
        joined_attribution = (
            f"{joined_attribution} | {suffix}" if joined_attribution else suffix
        )

    return AisBatch(
        records=merged_records,
        metadata=AisBatchMetadata(
            truncated=truncated,
            http_status=worst_status,
            retry_after_sec=max(retry_values) if retry_values else None,
            attribution=joined_attribution,
        ),
    )
