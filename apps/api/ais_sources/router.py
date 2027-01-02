"""健康度感知的 AIS 來源路由器：支援合成資料總開關、自動降級、N=3 遲滯恢復、429 退避與切換稽核紀錄。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from api.ais_sources.coverage import CoverageRegistry
from api.ais_sources.grid import GlobalGrid, GridCell, dedupe_records, split_antimeridian_bbox
from api.ais_sources.models import (
    AisBatch,
    AisBatchMetadata,
    AreaQuery,
    BBox,
    SourceAdapter,
    ensure_utc,
)
from api.ais_sources.staleness import (
    DEFAULT_STALENESS_THRESHOLDS,
    StalenessThresholds,
    evaluate_batch_staleness,
)

NO_LIVE_SOURCE_NOTICE = "無可用真實來源"


def _require_non_bool_int(value: int, field_name: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer")
    if value < minimum:
        raise ValueError(f"{field_name} must be >= {minimum}")
    return value


def _require_non_bool_finite_float(
    value: float,
    field_name: str,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field_name} must be finite")
    return result


def _status_severity(status: int | None) -> tuple[int, int]:
    """跨換日線多段查詢合併或空結果彙整時挑選最嚴重 HTTP 狀態：429 > 非 2xx > 2xx > None。"""
    if status is None:
        return (0, 0)
    if status == 429:
        return (3, status)
    if not (200 <= status < 300):
        return (2, status)
    return (1, status)


@dataclass(frozen=True)
class RouterConfig:
    """路由器開關、健康閘門、遲滯恢復與限流退避參數（數值閾值皆為可調預設值／經驗值）。"""

    use_synthetic: bool = False  # 顯式總開關：True 全部用合成資料；False 全部用真實來源
    staleness: StalenessThresholds = DEFAULT_STALENESS_THRESHOLDS
    min_fresh_ratio: float = 0.20  # 預設至少 20% 紀錄為 live（經驗值）
    min_fresh_count: int = 1  # 預設至少 1 筆 live 紀錄（經驗值）
    min_total_records: int = 1  # 預設至少 1 筆紀錄否則視為空回應（經驗值）
    recovery_successes_required: int = 3  # 預設連續 3 次健康探測才切回高優先來源（經驗值）
    default_rate_limit_backoff_s: float = 60.0  # HTTP 429 缺省 Retry-After 時的預設退避秒數（經驗值）

    def __post_init__(self) -> None:
        if not isinstance(self.use_synthetic, bool):
            raise ValueError("use_synthetic must be a bool")

        min_fresh_ratio = _require_non_bool_finite_float(
            self.min_fresh_ratio, "min_fresh_ratio"
        )
        if not (0.0 <= min_fresh_ratio <= 1.0):
            raise ValueError("min_fresh_ratio must be within [0.0, 1.0]")

        min_fresh_count = _require_non_bool_int(
            self.min_fresh_count, "min_fresh_count", minimum=0
        )
        min_total_records = _require_non_bool_int(
            self.min_total_records, "min_total_records", minimum=1
        )
        recovery_successes_required = _require_non_bool_int(
            self.recovery_successes_required,
            "recovery_successes_required",
            minimum=1,
        )
        default_backoff = _require_non_bool_finite_float(
            self.default_rate_limit_backoff_s, "default_rate_limit_backoff_s"
        )
        if default_backoff <= 0.0:
            raise ValueError("default_rate_limit_backoff_s must be positive")

        object.__setattr__(self, "min_fresh_ratio", min_fresh_ratio)
        object.__setattr__(self, "min_fresh_count", min_fresh_count)
        object.__setattr__(self, "min_total_records", min_total_records)
        object.__setattr__(
            self, "recovery_successes_required", recovery_successes_required
        )
        object.__setattr__(self, "default_rate_limit_backoff_s", default_backoff)


@dataclass(frozen=True)
class SourceHealthMetrics:
    """單次抓取批次的健康度評估結果與不健康原因列表。"""

    total_records: int
    live_count: int
    stale_count: int
    expired_count: int
    fresh_ratio: float
    median_age_s: float | None
    truncated: bool
    http_status: int | None
    retry_after_sec: int | None
    healthy: bool
    failure_reasons: tuple[str, ...]


def evaluate_source_health(
    batch: AisBatch,
    *,
    now: datetime,
    config: RouterConfig,
) -> SourceHealthMetrics:
    """綜合 HTTP 狀態、空回應與時效分布評估批次是否適合供即時態勢顯示。"""
    report = evaluate_batch_staleness(batch, now=now, thresholds=config.staleness)
    http_status = batch.metadata.http_status
    reasons: list[str] = []

    if http_status == 429:
        reasons.append("rate_limited_429")
    elif http_status is not None and not (200 <= http_status < 300):
        reasons.append("http_error")

    if report.total_records < config.min_total_records:
        reasons.append("empty_response")
    if report.is_frozen_snapshot:
        reasons.append("frozen_snapshot")
    if report.live_count < config.min_fresh_count:
        reasons.append("no_fresh_records")
    if report.fresh_ratio < config.min_fresh_ratio:
        reasons.append("low_fresh_ratio")

    failure_reasons = tuple(reasons)
    return SourceHealthMetrics(
        total_records=report.total_records,
        live_count=report.live_count,
        stale_count=report.stale_count,
        expired_count=report.expired_count,
        fresh_ratio=report.fresh_ratio,
        median_age_s=report.median_age_s,
        truncated=batch.metadata.truncated,
        http_status=http_status,
        retry_after_sec=batch.metadata.retry_after_sec,
        healthy=len(failure_reasons) == 0,
        failure_reasons=failure_reasons,
    )


@dataclass(frozen=True)
class SwitchAuditEvent:
    """不可變的來源選擇或切換稽核事件（無可用真實來源時 new_source 為 None）。"""

    timestamp: datetime
    region_key: str
    previous_source: str | None
    new_source: str | None
    reason: str
    metrics: SourceHealthMetrics | None
    consecutive_recovery_hits: int


@dataclass(frozen=True)
class RouteResult:
    """路由器單次 fetch 的完整輸出，嚴格區分合成模式與真實來源模式。"""

    region_key: str
    active_source: str | None
    is_synthetic: bool
    unavailable_notice: str | None
    batch: AisBatch
    metrics: SourceHealthMetrics
    failed_sources: dict[str, tuple[str, ...]]
    candidate_chain: tuple[str, ...]
    queried_cells: tuple[GridCell, ...]
    audit_events: tuple[SwitchAuditEvent, ...]


def _default_region_key(bbox: BBox) -> str:
    return f"bbox:{bbox.min_lat:g},{bbox.min_lon:g},{bbox.max_lat:g},{bbox.max_lon:g}"


def _format_unavailable_notice(
    failed_sources: Mapping[str, tuple[str, ...]],
    *,
    has_real_candidates: bool,
) -> str:
    """產生真實來源不可用時的明確提示與失敗原因摘要（不偽造或回退合成資料）。"""
    if not has_real_candidates:
        return f"{NO_LIVE_SOURCE_NOTICE}（無覆蓋的真實來源）"
    details = [
        f"{source}: {', '.join(reasons)}"
        for source, reasons in failed_sources.items()
    ]
    if not details:
        return NO_LIVE_SOURCE_NOTICE
    return f"{NO_LIVE_SOURCE_NOTICE}（{'；'.join(details)}）"


class AisSourceRouter:
    """依合成總開關與覆蓋網格優先鏈執行 AIS 抓取、健康降級、遲滯恢復與退避控制。

    - use_synthetic=True：所有查詢僅使用 synthetic_source，絕不呼叫任何真實轉接器。
    - use_synthetic=False：所有查詢僅使用真實來源，絕不呼叫或退回 synthetic_source。
    """

    def __init__(
        self,
        adapters: Mapping[str, SourceAdapter],
        registry: CoverageRegistry,
        *,
        grid: GlobalGrid | None = None,
        config: RouterConfig | None = None,
        synthetic_source: str = "synthetic",
    ) -> None:
        resolved_config = config if config is not None else RouterConfig()
        if resolved_config.use_synthetic and synthetic_source not in adapters:
            raise ValueError(
                f"synthetic_source {synthetic_source!r} must be present in adapters "
                "when use_synthetic=True"
            )
        self._adapters: dict[str, SourceAdapter] = dict(adapters)
        self._registry = registry
        self._grid = grid if grid is not None else GlobalGrid()
        self._config = resolved_config
        self._synthetic_source = synthetic_source

        self._active_source: dict[str, str | None] = {}
        self._backoff_until: dict[str, datetime] = {}
        self._recovery_streak: dict[tuple[str, str], int] = {}
        self._audit_history: list[SwitchAuditEvent] = []

    def audit_log(self) -> tuple[SwitchAuditEvent, ...]:
        """回傳累積至今的不可變切換稽核紀錄快照。"""
        return tuple(self._audit_history)

    def _fetch_adapter_batch(
        self,
        adapter: SourceAdapter,
        area: AreaQuery,
        *,
        now: datetime,
    ) -> AisBatch:
        """對跨換日線查詢執行分段抓取並合併去重、保留最嚴重狀態與截斷旗標。"""
        if getattr(adapter, "handles_antimeridian", False):
            return adapter.fetch(area, now=now)

        segments = split_antimeridian_bbox(area.to_bbox())
        if len(segments) == 1:
            return adapter.fetch(area, now=now)

        batches = [adapter.fetch(AreaQuery(bbox=seg), now=now) for seg in segments]
        merged_records = dedupe_records(
            record for batch in batches for record in batch.records
        )
        truncated = any(batch.metadata.truncated for batch in batches)

        worst_status: int | None = None
        for batch in batches:
            candidate_status = batch.metadata.http_status
            if _status_severity(candidate_status) > _status_severity(worst_status):
                worst_status = candidate_status

        retry_values = [
            batch.metadata.retry_after_sec
            for batch in batches
            if batch.metadata.retry_after_sec is not None
        ]
        retry_after_sec = max(retry_values) if retry_values else None

        attributions: list[str] = []
        for batch in batches:
            text = batch.metadata.attribution
            if text and text not in attributions:
                attributions.append(text)

        return AisBatch(
            records=merged_records,
            metadata=AisBatchMetadata(
                truncated=truncated,
                http_status=worst_status,
                retry_after_sec=retry_after_sec,
                attribution="; ".join(attributions),
            ),
        )

    def _emit_switch_event(
        self,
        *,
        timestamp: datetime,
        region_key: str,
        previous_source: str | None,
        new_source: str | None,
        reason: str,
        metrics: SourceHealthMetrics | None,
        consecutive_recovery_hits: int,
        emitted: list[SwitchAuditEvent],
    ) -> None:
        event = SwitchAuditEvent(
            timestamp=timestamp,
            region_key=region_key,
            previous_source=previous_source,
            new_source=new_source,
            reason=reason,
            metrics=metrics,
            consecutive_recovery_hits=consecutive_recovery_hits,
        )
        self._audit_history.append(event)
        emitted.append(event)

    @staticmethod
    def _is_recovery_candidate(
        source: str,
        prev_active: str | None,
        real_candidates: list[str],
    ) -> bool:
        """判斷候選來源相對於當前活躍真實來源是否屬高優先級恢復探測。"""
        if prev_active is None or prev_active == source:
            return False
        if prev_active not in real_candidates:
            return False
        return real_candidates.index(source) < real_candidates.index(prev_active)

    def _fetch_synthetic_mode(
        self,
        area: AreaQuery,
        *,
        now_utc: datetime,
        resolved_region_key: str,
        queried_cells: tuple[GridCell, ...],
    ) -> RouteResult:
        """合成模式：完全使用合成轉接器，不查詢覆蓋真實來源或呼叫任何真實轉接器。"""
        has_previous = resolved_region_key in self._active_source
        prev_active = self._active_source.get(resolved_region_key)
        emitted_events: list[SwitchAuditEvent] = []

        synthetic_adapter = self._adapters[self._synthetic_source]
        batch = self._fetch_adapter_batch(synthetic_adapter, area, now=now_utc)
        metrics = evaluate_source_health(batch, now=now_utc, config=self._config)

        self._active_source[resolved_region_key] = self._synthetic_source
        if not has_previous or prev_active != self._synthetic_source:
            self._emit_switch_event(
                timestamp=now_utc,
                region_key=resolved_region_key,
                previous_source=prev_active,
                new_source=self._synthetic_source,
                reason="synthetic_mode",
                metrics=metrics,
                consecutive_recovery_hits=0,
                emitted=emitted_events,
            )

        return RouteResult(
            region_key=resolved_region_key,
            active_source=self._synthetic_source,
            is_synthetic=True,
            unavailable_notice=None,
            batch=batch,
            metrics=metrics,
            failed_sources={},
            candidate_chain=(self._synthetic_source,),
            queried_cells=queried_cells,
            audit_events=tuple(emitted_events),
        )

    def fetch(
        self,
        area: AreaQuery,
        *,
        now: datetime,
        region_key: str | None = None,
    ) -> RouteResult:
        """依合成開關與覆蓋優先鏈抓取區域 AIS 資料。"""
        now_utc = ensure_utc(now)
        bbox = area.to_bbox()
        resolved_region_key = (
            region_key if region_key is not None else _default_region_key(bbox)
        )
        queried_cells = self._grid.cells_for_bbox(bbox)

        if self._config.use_synthetic:
            return self._fetch_synthetic_mode(
                area,
                now_utc=now_utc,
                resolved_region_key=resolved_region_key,
                queried_cells=queried_cells,
            )

        raw_chain = self._registry.resolve_area_chain(
            area,
            self._grid,
            fallback_source=None,
        )
        # 真實模式嚴格排除 synthetic_source 與任何宣告為 synthetic 類型的來源，
        # 防止異名合成來源被誤註冊進覆蓋表而混入真實資料流程。
        def _is_synthetic_source(source_name: str) -> bool:
            if source_name == self._synthetic_source:
                return True
            decl = self._registry.get(source_name)
            return decl is not None and decl.coverage_type == "synthetic"

        candidate_chain = tuple(
            source for source in raw_chain if not _is_synthetic_source(source)
        )
        real_candidates = [
            source for source in candidate_chain if source in self._adapters
        ]

        has_previous = resolved_region_key in self._active_source
        prev_active = self._active_source.get(resolved_region_key)
        failed_sources: dict[str, tuple[str, ...]] = {}
        emitted_events: list[SwitchAuditEvent] = []
        pending_recovery: tuple[str, AisBatch, SourceHealthMetrics, int] | None = None
        last_http_status: int | None = None
        retry_values: list[int] = []

        for source in real_candidates:
            streak_key = (resolved_region_key, source)
            backoff_until = self._backoff_until.get(source)
            if backoff_until is not None and now_utc < backoff_until:
                failed_sources[source] = ("in_backoff",)
                self._recovery_streak[streak_key] = 0
                continue

            adapter = self._adapters[source]
            try:
                batch = self._fetch_adapter_batch(adapter, area, now=now_utc)
            except Exception:
                failed_sources[source] = ("request_failed",)
                self._recovery_streak[streak_key] = 0
                continue

            metrics = evaluate_source_health(batch, now=now_utc, config=self._config)
            if not metrics.healthy:
                failed_sources[source] = metrics.failure_reasons
                self._recovery_streak[streak_key] = 0
                if _status_severity(metrics.http_status) > _status_severity(
                    last_http_status
                ):
                    last_http_status = metrics.http_status
                if metrics.retry_after_sec is not None:
                    retry_values.append(metrics.retry_after_sec)
                if metrics.http_status == 429:
                    backoff_s = (
                        float(metrics.retry_after_sec)
                        if metrics.retry_after_sec is not None
                        else self._config.default_rate_limit_backoff_s
                    )
                    self._backoff_until[source] = now_utc + timedelta(seconds=backoff_s)
                continue

            if self._is_recovery_candidate(source, prev_active, real_candidates):
                streak = self._recovery_streak.get(streak_key, 0) + 1
                self._recovery_streak[streak_key] = streak
                if streak >= self._config.recovery_successes_required:
                    self._recovery_streak[streak_key] = 0
                    self._active_source[resolved_region_key] = source
                    self._emit_switch_event(
                        timestamp=now_utc,
                        region_key=resolved_region_key,
                        previous_source=prev_active,
                        new_source=source,
                        reason="recovered_after_hysteresis",
                        metrics=metrics,
                        consecutive_recovery_hits=streak,
                        emitted=emitted_events,
                    )
                    return RouteResult(
                        region_key=resolved_region_key,
                        active_source=source,
                        is_synthetic=False,
                        unavailable_notice=None,
                        batch=batch,
                        metrics=metrics,
                        failed_sources=failed_sources,
                        candidate_chain=candidate_chain,
                        queried_cells=queried_cells,
                        audit_events=tuple(emitted_events),
                    )
                if pending_recovery is None:
                    pending_recovery = (source, batch, metrics, streak)
                continue

            self._recovery_streak[streak_key] = 0
            self._active_source[resolved_region_key] = source
            if prev_active != source:
                reason = "initial_selection" if prev_active is None else "failover"
                self._emit_switch_event(
                    timestamp=now_utc,
                    region_key=resolved_region_key,
                    previous_source=prev_active,
                    new_source=source,
                    reason=reason,
                    metrics=metrics,
                    consecutive_recovery_hits=0,
                    emitted=emitted_events,
                )
            return RouteResult(
                region_key=resolved_region_key,
                active_source=source,
                is_synthetic=False,
                unavailable_notice=None,
                batch=batch,
                metrics=metrics,
                failed_sources=failed_sources,
                candidate_chain=candidate_chain,
                queried_cells=queried_cells,
                audit_events=tuple(emitted_events),
            )

        # 若當前活躍真實來源本次失敗，且無其他非恢復真實來源可用，
        # 則直接切換至本次已通過健康閘門的高優先級探測來源。
        if pending_recovery is not None and prev_active is not None:
            rec_source, rec_batch, rec_metrics, rec_streak = pending_recovery
            self._recovery_streak[(resolved_region_key, rec_source)] = 0
            self._active_source[resolved_region_key] = rec_source
            self._emit_switch_event(
                timestamp=now_utc,
                region_key=resolved_region_key,
                previous_source=prev_active,
                new_source=rec_source,
                reason="failover",
                metrics=rec_metrics,
                consecutive_recovery_hits=rec_streak,
                emitted=emitted_events,
            )
            return RouteResult(
                region_key=resolved_region_key,
                active_source=rec_source,
                is_synthetic=False,
                unavailable_notice=None,
                batch=rec_batch,
                metrics=rec_metrics,
                failed_sources=failed_sources,
                candidate_chain=candidate_chain,
                queried_cells=queried_cells,
                audit_events=tuple(emitted_events),
            )

        empty_batch = AisBatch(
            records=(),
            metadata=AisBatchMetadata(
                truncated=False,
                http_status=last_http_status,
                retry_after_sec=max(retry_values) if retry_values else None,
                attribution="",
            ),
        )
        empty_metrics = evaluate_source_health(
            empty_batch, now=now_utc, config=self._config
        )
        unavailable_notice = _format_unavailable_notice(
            failed_sources,
            has_real_candidates=bool(real_candidates),
        )
        self._active_source[resolved_region_key] = None
        if not has_previous or prev_active is not None:
            self._emit_switch_event(
                timestamp=now_utc,
                region_key=resolved_region_key,
                previous_source=prev_active,
                new_source=None,
                reason="no_live_source",
                metrics=empty_metrics,
                consecutive_recovery_hits=0,
                emitted=emitted_events,
            )
        return RouteResult(
            region_key=resolved_region_key,
            active_source=None,
            is_synthetic=False,
            unavailable_notice=unavailable_notice,
            batch=empty_batch,
            metrics=empty_metrics,
            failed_sources=failed_sources,
            candidate_chain=candidate_chain,
            queried_cells=queried_cells,
            audit_events=tuple(emitted_events),
        )
