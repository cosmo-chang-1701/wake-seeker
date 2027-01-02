"""隔離資料查詢端點。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from api.db import Database
from api.dependencies import get_database
from api.errors import error_responses
from api.pipeline.queries import in_batch_content
from api.schemas.quarantine import QuarantineItem, QuarantineList, QuarantineReason

router = APIRouter()

# 超過 BIGINT 的 offset 會讓資料庫層出錯，應在參數驗證就擋下
_MAX_OFFSET = 2**63 - 1


@router.get(
    "/quarantine",
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def list_quarantine(
    database: Annotated[Database, Depends(get_database, scope="function")],
    batch_id: Annotated[str | None, Query(pattern=r"^batch-[0-9a-f]{16}$")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_OFFSET)] = 0,
) -> QuarantineList:
    where = ""
    # 長度隨是否篩選批次而異，不可讓型別固定為空 tuple
    params: tuple[str, ...] = ()
    if batch_id is not None:
        # 依批次內容篩選（同品質報告）：跨批次重複的內容只由最早的批次持有
        where, params = f" WHERE {in_batch_content('q.raw_id')}", (batch_id,)
    with database.snapshot():
        total = database.fetch_all(f"SELECT COUNT(*) AS total FROM quarantine q{where}", params)
        rows = database.fetch_all(
            "SELECT q.raw_id, q.batch_id, q.source, r.received_at, q.quarantined_at,"
            " r.payload AS raw_payload FROM quarantine q"
            f" JOIN raw_messages r ON r.raw_id = q.raw_id{where}"
            " ORDER BY q.raw_id LIMIT ? OFFSET ?",
            (*params, limit, offset),
        )
        reasons = _load_reasons(database, [row["raw_id"] for row in rows])
    items = [QuarantineItem(**row, reasons=reasons.get(row["raw_id"], [])) for row in rows]
    return QuarantineList(items=items, total=total[0]["total"])


def _load_reasons(database: Database, raw_ids: list[str]) -> dict[str, list[QuarantineReason]]:
    """整頁的隔離原因一次查回，避免逐筆查詢。"""
    if not raw_ids:
        return {}
    rows = database.fetch_all(
        "SELECT raw_id, reason, field FROM quarantine_reasons"
        f" WHERE raw_id IN ({', '.join('?' for _ in raw_ids)})"
        " ORDER BY raw_id, field, reason",
        raw_ids,
    )
    reasons: dict[str, list[QuarantineReason]] = {}
    for row in rows:
        reasons.setdefault(row["raw_id"], []).append(
            QuarantineReason(reason=row["reason"], field=row["field"])
        )
    return reasons
