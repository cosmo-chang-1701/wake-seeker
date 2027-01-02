"""AIS 資料來源狀態、覆蓋網格、具名海域、切換稽核與持久化模式切換端點。

X-Actor-Role 標頭自 FastAPI Request 讀取（不宣告 Header(...) 參數），
以維持 OpenAPI 產生器嚴格契約相容性；所有端點皆不發出外部網路請求。
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from api.ais_sources.regions import list_regions
from api.ais_sources.runtime import (
    AVAILABLE_LIVE_EVENT_TYPES,
    LIVE_UNAVAILABLE_NOTICE,
    UNAVAILABLE_LIVE_EVENT_TYPES,
    AisRuntimeContext,
    build_coverage_cells,
    build_status_snapshot,
    get_persisted_ais_mode,
    get_runtime_context,
    list_ais_mode_audit,
    set_persisted_ais_mode,
    set_runtime_mode,
)
from api.db import Database
from api.dependencies import get_database
from api.errors import ApiError, error_responses
from api.schemas.ais_sources import (
    AisAuditResponse,
    AisCoverageResponse,
    AisModeAuditItem,
    AisModeUpdateRequest,
    AisModeUpdateResponse,
    AisRegionsResponse,
    AisSourcesStatusResponse,
    RegionItem,
    SwitchAuditItem,
)

router = APIRouter()

_DatabaseDependency = Annotated[Database, Depends(get_database, scope="function")]
_STATIC_READ_RESPONSES = error_responses("host_not_allowed", "internal_error")
_DB_READ_RESPONSES = error_responses(
    "host_not_allowed", "internal_error", "database_unavailable"
)
_MODE_UPDATE_RESPONSES = error_responses(
    "host_not_allowed",
    "permission_denied",
    "invalid_request",
    "internal_error",
    "database_unavailable",
)


@router.get("/ais-sources/status", responses=_DB_READ_RESPONSES)
def ais_sources_status(
    context: Annotated[AisRuntimeContext, Depends(get_runtime_context)],
    database: _DatabaseDependency,
) -> AisSourcesStatusResponse:
    persisted_mode = get_persisted_ais_mode(database)
    snapshot = build_status_snapshot(
        context.settings,
        context.router,
        configured_sources=context.configured_sources,
        mode_override=persisted_mode,
    )
    return AisSourcesStatusResponse.model_validate(snapshot)


@router.post("/ais-sources/mode", responses=_MODE_UPDATE_RESPONSES)
def update_ais_sources_mode(
    payload: AisModeUpdateRequest,
    request: Request,
    database: _DatabaseDependency,
) -> AisModeUpdateResponse:
    raw_role = request.headers.get("X-Actor-Role")
    try:
        updated = set_persisted_ais_mode(
            database,
            new_mode=payload.mode,
            actor=payload.actor,
            raw_role=raw_role,
            reason=payload.reason,
        )
    except PermissionError as error:
        raise ApiError(403, "permission_denied", str(error)) from error
    except ValueError as error:
        raise ApiError(422, "invalid_request", str(error)) from error

    set_runtime_mode(updated.mode)
    is_synthetic = updated.mode == "synthetic"
    return AisModeUpdateResponse(
        mode=updated.mode,
        is_synthetic=is_synthetic,
        previous_mode=updated.previous_mode,
        updated_by=updated.updated_by,
        updated_role=updated.updated_role,
        reason=updated.reason,
        updated_at=updated.updated_at,
        rf_available=is_synthetic,
        available_event_types=(
            ["dark_target", "ais_gap", "implausible_jump", "station_degraded"]
            if is_synthetic
            else list(AVAILABLE_LIVE_EVENT_TYPES)
        ),
        unavailable_event_types=(
            [] if is_synthetic else list(UNAVAILABLE_LIVE_EVENT_TYPES)
        ),
        unavailable_notice=None if is_synthetic else LIVE_UNAVAILABLE_NOTICE,
    )


@router.get("/ais-sources/coverage", responses=_STATIC_READ_RESPONSES)
def ais_sources_coverage(
    context: Annotated[AisRuntimeContext, Depends(get_runtime_context)],
) -> AisCoverageResponse:
    coverage = build_coverage_cells(
        context.settings, context.registry, grid=context.grid
    )
    return AisCoverageResponse.model_validate(coverage)


@router.get("/ais-sources/regions", responses=_STATIC_READ_RESPONSES)
def ais_sources_regions() -> AisRegionsResponse:
    items = [
        RegionItem(
            region_id=region.region_id,
            label=region.label,
            min_lat=region.bbox.min_lat,
            min_lon=region.bbox.min_lon,
            max_lat=region.bbox.max_lat,
            max_lon=region.bbox.max_lon,
            description=region.description,
        )
        for region in list_regions()
    ]
    return AisRegionsResponse(items=items, total=len(items))


@router.get("/ais-sources/audit", responses=_DB_READ_RESPONSES)
def ais_sources_audit(
    context: Annotated[AisRuntimeContext, Depends(get_runtime_context)],
    database: _DatabaseDependency,
) -> AisAuditResponse:
    events = context.router.audit_log()
    items = [
        SwitchAuditItem(
            timestamp=event.timestamp.isoformat().replace("+00:00", "Z"),
            region_key=event.region_key,
            previous_source=event.previous_source,
            new_source=event.new_source,
            reason=event.reason,
            consecutive_recovery_hits=event.consecutive_recovery_hits,
            total_records=event.metrics.total_records if event.metrics else None,
            live_count=event.metrics.live_count if event.metrics else None,
            stale_count=event.metrics.stale_count if event.metrics else None,
            expired_count=event.metrics.expired_count if event.metrics else None,
            fresh_ratio=event.metrics.fresh_ratio if event.metrics else None,
            http_status=event.metrics.http_status if event.metrics else None,
            failure_reasons=list(event.metrics.failure_reasons) if event.metrics else [],
        )
        for event in events
    ]
    mode_audit_records = list_ais_mode_audit(database)
    mode_audit = [
        AisModeAuditItem(
            audit_id=record.audit_id,
            action=record.action,
            actor=record.actor,
            actor_role=record.actor_role,
            previous_mode=record.previous_mode,
            new_mode=record.new_mode,
            reason=record.reason,
            created_at=record.created_at,
        )
        for record in mode_audit_records
    ]
    return AisAuditResponse(items=items, total=len(items), mode_audit=mode_audit)
