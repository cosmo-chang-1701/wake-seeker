"""M8 情境重播、分層評估、A/B 比較、即時 WebSocket 與 RBAC 稽核遮罩模組。"""

from api.replay.ab_compare import AbCompareReport, AbKind, AbVariantResult, run_ab_comparison
from api.replay.audit_masking import (
    MASKED_NOTE_PLACEHOLDER,
    AuditTableFilter,
    MaskingLevel,
    UnifiedAuditEvent,
    mask_identifier,
    mask_note,
    masking_level_for_role,
    query_unified_audit_events,
    resolve_audit_role,
)
from api.replay.engine import (
    ReplayReport,
    ReplayStep,
    ReplayThresholds,
    StepKind,
    run_scenario_replay,
)
from api.replay.metrics import (
    FreshnessLayer,
    LayeredMetrics,
    ReplayObservation,
    SourceLayer,
    classify_freshness_layer,
    compute_layered_metrics,
    format_evaluation_markdown,
)
from api.replay.ws import (
    RealtimeEventMessage,
    RealtimeEventType,
    RealtimeHub,
    get_realtime_hub,
)

__all__ = [
    "MASKED_NOTE_PLACEHOLDER",
    "AbCompareReport",
    "AbKind",
    "AbVariantResult",
    "AuditTableFilter",
    "FreshnessLayer",
    "LayeredMetrics",
    "MaskingLevel",
    "RealtimeEventMessage",
    "RealtimeEventType",
    "RealtimeHub",
    "ReplayObservation",
    "ReplayReport",
    "ReplayStep",
    "ReplayThresholds",
    "SourceLayer",
    "StepKind",
    "UnifiedAuditEvent",
    "classify_freshness_layer",
    "compute_layered_metrics",
    "format_evaluation_markdown",
    "get_realtime_hub",
    "mask_identifier",
    "mask_note",
    "masking_level_for_role",
    "query_unified_audit_events",
    "resolve_audit_role",
    "run_ab_comparison",
    "run_scenario_replay",
]
