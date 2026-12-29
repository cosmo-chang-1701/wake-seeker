"""事件查詢與人工處置端點。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from api import event_queries
from api.db import Database
from api.dependencies import get_database
from api.dispositions import event_not_found, record_disposition
from api.schemas.common import EventStatus, EventTypeName, ItemList
from api.schemas.events import (
    DispositionRequest,
    DispositionResult,
    EventDetail,
    EventSummary,
)

router = APIRouter()

_DatabaseDependency = Annotated[Database, Depends(get_database, scope="function")]
_EventId = Annotated[str, Path(pattern=r"^evt-[0-9a-f]{16}$")]
# 超過 64 位元整數的位移量會讓資料庫驅動丟出例外
_MAX_OFFSET = 2**63 - 1


@router.get("/events")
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


@router.get("/events/{event_id}")
def get_event(database: _DatabaseDependency, event_id: _EventId) -> EventDetail:
    detail = event_queries.get_event_detail(database, event_id)
    if detail is None:
        raise event_not_found()
    return detail


@router.post("/events/{event_id}/disposition", status_code=201)
def create_disposition(
    database: _DatabaseDependency, event_id: _EventId, request: DispositionRequest
) -> DispositionResult:
    return record_disposition(database, event_id, request)
