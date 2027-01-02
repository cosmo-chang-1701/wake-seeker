"""AIS 紀錄時效評估與冷凍快照（frozen_snapshot）批次閘門。"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime

from api.ais_sources.models import (
    AisBatch,
    AisRecord,
    BatchFreshnessStatus,
    StalenessLevel,
    ensure_utc,
)


def _validate_threshold(value: float, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite non-negative number")
    result = float(value)
    if not math.isfinite(result) or result < 0.0:
        raise ValueError(f"{field_name} must be finite and non-negative")
    return result


@dataclass(frozen=True)
class StalenessThresholds:
    """時效分級與批次冷凍判定閾值（皆為可調預設值／經驗值，非外部標準）。"""

    live_max_age_s: float = 900.0  # 預設 15 分鐘（經驗值）
    stale_max_age_s: float = 3600.0  # 預設 60 分鐘（經驗值）
    frozen_median_age_s: float = 3600.0  # 預設中位數超過 60 分鐘視為冷凍快照（經驗值）

    def __post_init__(self) -> None:
        live_max = _validate_threshold(self.live_max_age_s, "live_max_age_s")
        stale_max = _validate_threshold(self.stale_max_age_s, "stale_max_age_s")
        frozen_median = _validate_threshold(
            self.frozen_median_age_s, "frozen_median_age_s"
        )
        if live_max > stale_max:
            raise ValueError("live_max_age_s must be less than or equal to stale_max_age_s")
        object.__setattr__(self, "live_max_age_s", live_max)
        object.__setattr__(self, "stale_max_age_s", stale_max)
        object.__setattr__(self, "frozen_median_age_s", frozen_median)


DEFAULT_STALENESS_THRESHOLDS = StalenessThresholds()


@dataclass(frozen=True)
class RecordStaleness:
    """單筆紀錄相對於參考時刻的定位年齡與時效等級。"""

    age_s: float
    level: StalenessLevel


@dataclass(frozen=True)
class BatchStalenessReport:
    """整批 AIS 紀錄的時效統計與冷凍快照判定結果。"""

    total_records: int
    live_count: int
    stale_count: int
    expired_count: int
    median_age_s: float | None
    fresh_ratio: float
    newest_position_at: datetime | None
    oldest_position_at: datetime | None
    is_frozen_snapshot: bool
    status: BatchFreshnessStatus
    record_statuses: tuple[RecordStaleness, ...]


def evaluate_record_staleness(
    position_at: datetime,
    *,
    now: datetime,
    thresholds: StalenessThresholds = DEFAULT_STALENESS_THRESHOLDS,
) -> RecordStaleness:
    """僅以 position_at 計算定位年齡，避免剛抓到的舊快取被 received_at 誤判為即時。"""
    age_s = (ensure_utc(now) - ensure_utc(position_at)).total_seconds()
    level: StalenessLevel
    if age_s <= thresholds.live_max_age_s:
        level = "live"
    elif age_s <= thresholds.stale_max_age_s:
        level = "stale"
    else:
        level = "expired"
    return RecordStaleness(age_s=age_s, level=level)


def evaluate_batch_staleness(
    batch: AisBatch,
    *,
    now: datetime,
    thresholds: StalenessThresholds = DEFAULT_STALENESS_THRESHOLDS,
) -> BatchStalenessReport:
    """統計批次時效分布；若整體中位數過舊即標記 frozen_snapshot 以阻止下游當作即時態勢。"""
    now_utc = ensure_utc(now)
    record_statuses = tuple(
        evaluate_record_staleness(record.position_at, now=now_utc, thresholds=thresholds)
        for record in batch.records
    )
    total_records = len(record_statuses)
    if total_records == 0:
        return BatchStalenessReport(
            total_records=0,
            live_count=0,
            stale_count=0,
            expired_count=0,
            median_age_s=None,
            fresh_ratio=0.0,
            newest_position_at=None,
            oldest_position_at=None,
            is_frozen_snapshot=False,
            status="empty",
            record_statuses=(),
        )

    live_count = sum(1 for item in record_statuses if item.level == "live")
    stale_count = sum(1 for item in record_statuses if item.level == "stale")
    expired_count = total_records - live_count - stale_count
    median_age_s = float(statistics.median(item.age_s for item in record_statuses))
    positions = [record.position_at for record in batch.records]
    is_frozen_snapshot = median_age_s > thresholds.frozen_median_age_s
    status: BatchFreshnessStatus = "frozen_snapshot" if is_frozen_snapshot else "fresh"

    return BatchStalenessReport(
        total_records=total_records,
        live_count=live_count,
        stale_count=stale_count,
        expired_count=expired_count,
        median_age_s=median_age_s,
        fresh_ratio=live_count / total_records,
        newest_position_at=max(positions),
        oldest_position_at=min(positions),
        is_frozen_snapshot=is_frozen_snapshot,
        status=status,
        record_statuses=record_statuses,
    )


def filter_situational_records(
    batch: AisBatch,
    *,
    now: datetime,
    thresholds: StalenessThresholds = DEFAULT_STALENESS_THRESHOLDS,
) -> tuple[AisRecord, ...]:
    """回傳可供即時態勢顯示的紀錄；若整批為 frozen_snapshot 或空批次則全部阻擋。"""
    report = evaluate_batch_staleness(batch, now=now, thresholds=thresholds)
    if report.status != "fresh":
        return ()
    return tuple(
        record
        for record, status in zip(batch.records, report.record_statuses, strict=True)
        if status.level != "expired"
    )
