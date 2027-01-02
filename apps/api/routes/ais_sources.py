"""AIS 資料來源狀態、覆蓋網格、具名海域與切換稽核之唯讀查詢端點（零外部網路呼叫）。"""

from typing import Annotated

from fastapi import APIRouter, Depends

from api.ais_sources.regions import list_regions
from api.ais_sources.runtime import (
    AisRuntimeContext,
    build_coverage_cells,
    build_status_snapshot,
    get_runtime_context,
)
from api.errors import error_responses
from api.schemas.ais_sources import (
    AisAuditResponse,
    AisCoverageResponse,
    AisRegionsResponse,
    AisSourcesStatusResponse,
    RegionItem,
    SwitchAuditItem,
)

router = APIRouter()

_READ_ONLY_RESPONSES = error_responses("host_not_allowed", "internal_error")


@router.get("/ais-sources/status", responses=_READ_ONLY_RESPONSES)
def ais_sources_status(
    context: Annotated[AisRuntimeContext, Depends(get_runtime_context)],
) -> AisSourcesStatusResponse:
    snapshot = build_status_snapshot(
        context.settings,
        context.router,
        configured_sources=context.configured_sources,
    )
    return AisSourcesStatusResponse.model_validate(snapshot)


@router.get("/ais-sources/coverage", responses=_READ_ONLY_RESPONSES)
def ais_sources_coverage(
    context: Annotated[AisRuntimeContext, Depends(get_runtime_context)],
) -> AisCoverageResponse:
    coverage = build_coverage_cells(
        context.settings, context.registry, grid=context.grid
    )
    return AisCoverageResponse.model_validate(coverage)


@router.get("/ais-sources/regions", responses=_READ_ONLY_RESPONSES)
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


@router.get("/ais-sources/audit", responses=_READ_ONLY_RESPONSES)
def ais_sources_audit(
    context: Annotated[AisRuntimeContext, Depends(get_runtime_context)],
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
    return AisAuditResponse(items=items, total=len(items))
