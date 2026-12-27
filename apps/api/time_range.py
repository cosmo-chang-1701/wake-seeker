"""查詢端點共用的 from／to 時間範圍參數。"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Query

from api.errors import ApiError
from api.pipeline.timeutil import parse_iso_ms


@dataclass(frozen=True)
class TimeRange:
    """兩端皆含；None 表示該端不設限。"""

    from_ms: int | None
    to_ms: int | None

    def filters(self, column: str) -> tuple[list[str], list[int]]:
        # 只加入實際有給的條件：「? IS NULL OR ...」在 PostgreSQL 無法推斷型別
        bounds = ((">=", self.from_ms), ("<=", self.to_ms))
        clauses = [f"{column} {operator} ?" for operator, value in bounds if value is not None]
        return clauses, [value for _, value in bounds if value is not None]


def get_time_range(
    # from 是 Python 保留字，只能用別名接收
    from_text: Annotated[str | None, Query(alias="from")] = None,
    to_text: Annotated[str | None, Query(alias="to")] = None,
) -> TimeRange:
    from_ms = _parse_bound("from", from_text)
    to_ms = _parse_bound("to", to_text)
    if from_ms is not None and to_ms is not None and from_ms > to_ms:
        raise ApiError(422, "invalid_request", "from 不可晚於 to")
    return TimeRange(from_ms, to_ms)


def _parse_bound(name: str, text: str | None) -> int | None:
    if text is None:
        return None
    epoch_ms = parse_iso_ms(text)
    if epoch_ms is None:
        # 不回顯輸入內容
        raise ApiError(422, "invalid_request", f"{name} 須為含時區的 ISO 8601 時間")
    return epoch_ms
