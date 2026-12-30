"""人工處置：事件狀態只在此變更，且一律與稽核紀錄同一交易。"""

import uuid

from api.db import Database
from api.errors import ApiError
from api.event_queries import current_evidence, find_event
from api.pipeline.timeutil import now_text
from api.schemas.events import (
    DISPOSITION_COLUMNS,
    DispositionRecord,
    DispositionRequest,
    DispositionResult,
)


def event_not_found() -> ApiError:
    return ApiError(404, "event_not_found", "找不到指定的事件")


def disposition_not_found() -> ApiError:
    return ApiError(404, "disposition_not_found", "找不到指定的處置紀錄")


def record_disposition(
    database: Database, event_id: str, request: DispositionRequest
) -> DispositionResult:
    # 狀態沒有改變的處置只會在稽核歷程留下雜訊
    if request.status == request.expected_status:
        raise ApiError(422, "invalid_request", "新狀態與目前狀態相同，無須處置")
    with database.transaction():
        _change_status(database, event_id, request)
        # 須在更新之後取號：該列已鎖定，同一事件的其他處置要等本交易結束
        record = _insert_record(database, event_id, request)
        event = find_event(database, event_id)
        assert event is not None
    return DispositionResult(event=event, disposition=record)


def _change_status(database: Database, event_id: str, request: DispositionRequest) -> None:
    """以條件式更新比對操作員看到的狀態，兩種方言都不需明確鎖列即可擋下同時處置。"""
    changed = database.execute(
        "UPDATE events SET status = ? WHERE event_id = ? AND status = ? AND is_current = 1",
        (request.status, event_id, request.expected_status),
    )
    if changed == 1:
        return
    event = find_event(database, event_id)
    if event is None:
        raise event_not_found()
    if not event.is_current:
        raise ApiError(409, "event_not_current", "此事件已不是現行事件，無法處置")
    raise ApiError(
        409,
        "event_status_conflict",
        f"事件目前狀態為 {event.status}，請重新整理後再處置",
    )


def _new_disposition_id() -> str:
    return f"dsp-{uuid.uuid4().hex}"


def _insert_record(
    database: Database, event_id: str, request: DispositionRequest
) -> DispositionRecord:
    record = DispositionRecord(
        disposition_id=_new_disposition_id(),
        event_id=event_id,
        previous_status=request.expected_status,
        new_status=request.status,
        operator_role=request.operator_role,
        note=request.note,
        disposed_at=now_text(),
        # 與狀態變更同一交易讀取，快照即為寫入這筆紀錄時的證據
        evidence_json=current_evidence(database, event_id),
        evidence_json_omitted=False,
        evidence_changed=False,
    )
    rows = database.fetch_all(
        "SELECT COALESCE(MAX(seq), 0) + 1 AS seq FROM event_dispositions WHERE event_id = ?",
        (event_id,),
    )
    values = {**record.model_dump(include=set(DISPOSITION_COLUMNS)), "seq": rows[0]["seq"]}
    database.execute(
        f"INSERT INTO event_dispositions ({', '.join(values)})"
        f" VALUES ({', '.join('?' for _ in values)})",
        list(values.values()),
    )
    return record
