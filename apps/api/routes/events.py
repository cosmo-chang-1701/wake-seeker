"""事件查詢與人工處置端點。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from api import event_queries
from api.db import Database
from api.dependencies import get_database
from api.dispositions import disposition_not_found, event_not_found, record_disposition
from api.errors import error_responses
from api.schemas.common import EventStatus, EventTypeName, ItemList
from api.schemas.events import (
    CorrelationEvidence,
    DispositionRecord,
    DispositionRequest,
    DispositionResult,
    EventDetail,
    EventSummary,
    GapEvidence,
    VersionedItemList,
)

router = APIRouter()

_DatabaseDependency = Annotated[Database, Depends(get_database, scope="function")]
_EventId = Annotated[str, Path(pattern=r"^evt-[0-9a-f]{16}$")]
# 超過 64 位元整數的位移量會讓資料庫驅動丟出例外
_MAX_OFFSET = 2**63 - 1
_DispositionId = Annotated[str, Path(pattern=r"^dsp-[0-9a-f]{32}$")]
_PageLimit = Annotated[int, Query(ge=1, le=event_queries.MAX_CORRELATIONS)]
_PageOffset = Annotated[int, Query(ge=0, le=_MAX_OFFSET)]


@router.get(
    "/events",
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def list_events(
    database: _DatabaseDependency,
    status: EventStatus | None = None,
    event_type: Annotated[EventTypeName | None, Query(alias="type")] = None,
    batch_id: Annotated[str | None, Query(pattern=r"^batch-[0-9a-f]{16}$")] = None,
    include_superseded: bool = False,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    offset: Annotated[int, Query(ge=0, le=_MAX_OFFSET)] = 0,
) -> ItemList[EventSummary]:
    return event_queries.list_events(
        database,
        status=status,
        event_type=event_type,
        batch_id=batch_id,
        include_superseded=include_superseded,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/events/{event_id}",
    responses=error_responses(
        "host_not_allowed",
        "event_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def get_event(database: _DatabaseDependency, event_id: _EventId) -> EventDetail:
    detail = event_queries.get_event_detail(database, event_id)
    if detail is None:
        raise event_not_found()
    return detail


@router.get(
    "/events/{event_id}/correlations",
    responses=error_responses(
        "host_not_allowed",
        "event_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def list_correlations(
    database: _DatabaseDependency,
    event_id: _EventId,
    limit: _PageLimit = event_queries.MAX_CORRELATIONS,
    offset: _PageOffset = 0,
) -> VersionedItemList[CorrelationEvidence]:
    page = event_queries.list_correlations(database, event_id, limit=limit, offset=offset)
    if page is None:
        raise event_not_found()
    return page


@router.get(
    "/events/{event_id}/evidence",
    responses=error_responses(
        "host_not_allowed",
        "event_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def list_gap_evidence(
    database: _DatabaseDependency,
    event_id: _EventId,
    limit: _PageLimit = event_queries.MAX_CORRELATIONS,
    offset: _PageOffset = 0,
) -> VersionedItemList[GapEvidence]:
    page = event_queries.list_gap_evidence(database, event_id, limit=limit, offset=offset)
    if page is None:
        raise event_not_found()
    return page


@router.get(
    "/events/{event_id}/dispositions/{disposition_id}",
    responses=error_responses(
        "host_not_allowed",
        "event_not_found",
        "disposition_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def get_disposition(
    database: _DatabaseDependency, event_id: _EventId, disposition_id: _DispositionId
) -> DispositionRecord:
    event_exists, record = event_queries.get_disposition(database, event_id, disposition_id)
    if not event_exists:
        raise event_not_found()
    if record is None:
        raise disposition_not_found()
    return record


@router.post(
    "/events/{event_id}/disposition",
    status_code=201,
    responses=error_responses(
        "host_not_allowed",
        "event_not_found",
        "event_not_current",
        "event_status_conflict",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def create_disposition(
    database: _DatabaseDependency, event_id: _EventId, request: DispositionRequest
) -> DispositionResult:
    return record_disposition(database, event_id, request)
