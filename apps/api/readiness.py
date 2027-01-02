"""就緒檢查：回報 API 目前能否查詢資料庫。"""

from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import Depends
from pydantic import BaseModel, ConfigDict

from api.db import connect, database_url_from_env
from api.errors import ApiError

# 探測應快速給出答案，故期限遠短於一般請求；經驗值。
# 僅限制語句與鎖等待；建立連線另受 api.db 的連線期限（預設 5 秒）限制
PROBE_TIMEOUT_S = 2


class HealthStatus(BaseModel):
    # 序列化時一律輸出預設值，OpenAPI 應將 status 標記為必填
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    status: Literal["ok"] = "ok"


async def _probe_slot() -> AsyncIterator[None]:
    """占住唯一的探測名額直到連線關閉；本身不做事，名額由 _PROBE_SLOT 控管。"""
    yield


# 探測另有名額：若與一般請求共用，API 忙碌時會被誤判為未就緒；
# 上限一條使大量探測不會耗盡資料庫連線，多出的探測在事件迴圈上等待。
# 代價：資料庫無回應時，排隊中的探測要為前面每個探測各多等約一次連線期限
_PROBE_SLOT = Depends(_probe_slot, scope="function", max_concurrency=1)


def readyz(slot: Annotated[None, _PROBE_SLOT] = None) -> HealthStatus:
    """每次探測自行開一條連線，才能反映當下是否連得上資料庫。"""
    try:
        database = connect(database_url_from_env())
        try:
            database.set_timeouts(statement_s=PROBE_TIMEOUT_S, lock_s=PROBE_TIMEOUT_S)
            database.fetch_all("SELECT 1")
        finally:
            database.close()
    except Exception:
        # 不論原因（含未設定或格式錯誤的網址）一律回應相同內容；
        # from None：原始訊息可能含連線資訊，不往外傳遞
        raise ApiError(503, "database_unavailable", "目前無法連線資料庫，請稍後再試") from None
    return HealthStatus()
