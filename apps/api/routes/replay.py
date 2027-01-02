"""M8 情境重播、A/B 比較、統一 RBAC 稽核遮罩查詢與 WebSocket 即時推送端點。

X-Actor-Role 標頭自 FastAPI Request 讀取（不宣告 Header(...) 參數），
以維持 OpenAPI 產生器嚴格契約相容性；唯讀稽核端點缺省標頭一律 fail-closed 為 viewer。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, WebSocket, WebSocketDisconnect

from api.db import Database
from api.dependencies import get_database
from api.errors import ApiError, error_responses
from api.replay.ab_compare import run_ab_comparison
from api.replay.audit_masking import (
    AuditTableFilter,
    masking_level_for_role,
    query_unified_audit_events,
    resolve_audit_role,
)
from api.replay.engine import run_scenario_replay
from api.replay.metrics import LayeredMetrics
from api.replay.ws import get_realtime_hub
from api.schemas.replay import (
    AbCompareReportResponse,
    AbCompareRequest,
    AbVariantResultResponse,
    CoaWeightsReplayInput,
    LayeredMetricsResponse,
    ReplayReportResponse,
    ReplayRunRequest,
    ReplayStepResponse,
    ReplayThresholdsResponse,
    UnifiedAuditEventResponse,
    UnifiedAuditListResponse,
)
from api.workflow.coa import CoaWeights

router = APIRouter()

_DatabaseDependency = Annotated[Database, Depends(get_database, scope="function")]
_MAX_OFFSET = 2**63 - 1
_PageLimit = Annotated[int, Query(ge=1, le=1000)]
_PageOffset = Annotated[int, Query(ge=0, le=_MAX_OFFSET)]


def _to_coa_weights(data: CoaWeightsReplayInput | None) -> CoaWeights | None:
    if data is None:
        return None
    return CoaWeights(
        coverage_weight=data.coverage_weight,
        speed_weight=data.speed_weight,
        cost_weight=data.cost_weight,
        risk_weight=data.risk_weight,
    )


def _to_metrics_response(m: LayeredMetrics) -> LayeredMetricsResponse:
    return LayeredMetricsResponse(
        layer_key=m.layer_key,
        sample_count=m.sample_count,
        tp=m.tp,
        fp=m.fp,
        fn=m.fn,
        tn=m.tn,
        precision=m.precision,
        recall=m.recall,
        f1=m.f1,
        mean_detection_latency_s=m.mean_detection_latency_s,
        mean_human_confirm_time_s=m.mean_human_confirm_time_s,
        coa_adoption_rate=m.coa_adoption_rate,
        mean_closure_time_s=m.mean_closure_time_s,
        performance_claim_allowed=m.performance_claim_allowed,
    )


@router.post(
    "/replay/run",
    response_model=ReplayReportResponse,
    responses=error_responses("host_not_allowed", "invalid_request", "internal_error"),
)
def run_replay(request: ReplayRunRequest) -> ReplayReportResponse:
    try:
        report = run_scenario_replay(
            seed=request.seed,
            sample_count=request.sample_count,
            fp_cost=request.fp_cost,
            fn_cost=request.fn_cost,
            coa_weights=_to_coa_weights(request.coa_weights),
            use_ml=request.use_ml,
        )
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from None

    return ReplayReportResponse(
        seed=report.seed,
        is_synthetic=report.is_synthetic,
        source=report.source,
        model_name=report.model_name,
        model_version=report.model_version,
        feature_version=report.feature_version,
        thresholds=ReplayThresholdsResponse(
            fp_cost=report.thresholds.fp_cost,
            fn_cost=report.thresholds.fn_cost,
            risk_threshold=report.thresholds.risk_threshold,
        ),
        total_steps=report.total_steps,
        steps=[
            ReplayStepResponse(
                seq=s.seq,
                step_kind=s.step_kind,
                timestamp=s.timestamp,
                source=s.source,
                station=s.station,
                position_at=s.position_at,
                age_s=s.age_s,
                source_layer=s.source_layer,
                freshness_layer=s.freshness_layer,
                summary=s.summary,
            )
            for s in report.steps
        ],
        overall_metrics=_to_metrics_response(report.overall_metrics),
        by_source=[_to_metrics_response(item) for item in report.by_source],
        by_freshness=[_to_metrics_response(item) for item in report.by_freshness],
        limitations=list(report.limitations),
        report_markdown=report.report_markdown,
        report_hash=report.report_hash,
    )


@router.post(
    "/replay/ab-compare",
    response_model=AbCompareReportResponse,
    responses=error_responses("host_not_allowed", "invalid_request", "internal_error"),
)
def run_replay_ab_compare(request: AbCompareRequest) -> AbCompareReportResponse:
    try:
        report = run_ab_comparison(
            seed=request.seed,
            sample_count=request.sample_count,
            threshold_a=request.threshold_a,
            threshold_b=request.threshold_b,
            coa_weights_a=_to_coa_weights(request.coa_weights_a),
            coa_weights_b=_to_coa_weights(request.coa_weights_b),
        )
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from None

    return AbCompareReportResponse(
        seed=report.seed,
        is_synthetic=report.is_synthetic,
        sample_count=report.sample_count,
        test_size=report.test_size,
        variants=[
            AbVariantResultResponse(
                variant_name=v.variant_name,
                kind=v.kind,
                precision=v.precision,
                recall=v.recall,
                f1=v.f1,
                fp=v.fp,
                fn=v.fn,
                coa_adoption_rate=v.coa_adoption_rate,
                top_action_type=v.top_action_type,
                mean_closure_time_s=v.mean_closure_time_s,
                report_hash=v.report_hash,
            )
            for v in report.variants
        ],
        winner_by_f1=report.winner_by_f1,
        summary=report.summary,
    )


@router.get(
    "/audit/events",
    response_model=UnifiedAuditListResponse,
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def list_unified_audit_events(
    request: Request,
    database: _DatabaseDependency,
    limit: _PageLimit = 100,
    offset: _PageOffset = 0,
    table_filter: AuditTableFilter = "all",
) -> UnifiedAuditListResponse:
    role = resolve_audit_role(request.headers.get("X-Actor-Role"))
    with database.snapshot():
        items, total = query_unified_audit_events(
            database,
            role=role,
            limit=limit,
            offset=offset,
            table_filter=table_filter,
        )
    return UnifiedAuditListResponse(
        items=[
            UnifiedAuditEventResponse(
                audit_key=item.audit_key,
                table_name=item.table_name,
                record_id=item.record_id,
                action=item.action,
                actor=item.actor,
                actor_role=item.actor_role,
                note_or_reason=item.note_or_reason,
                reference_id=item.reference_id,
                timestamp=item.timestamp,
                masking_level=item.masking_level,
            )
            for item in items
        ],
        total=total,
        effective_role=role,
        masking_level=masking_level_for_role(role),
    )


@router.websocket("/ws/events")
async def websocket_events(websocket: WebSocket) -> None:
    hub = get_realtime_hub()
    await hub.connect(websocket)
    try:
        await websocket.send_json(hub.snapshot_heartbeat(payload_summary="connected").to_dict())
        while True:
            incoming = await websocket.receive_text()
            if incoming.strip().lower() == "ping":
                await websocket.send_json(
                    hub.snapshot_heartbeat(payload_summary="pong").to_dict()
                )
            else:
                await websocket.send_json(
                    hub.snapshot_heartbeat(payload_summary="ack").to_dict()
                )
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(websocket)
