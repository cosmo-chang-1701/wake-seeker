"""端點共用的相依項目。"""

from collections.abc import AsyncIterator, Iterator
from functools import lru_cache
from typing import Annotated

import psycopg
from fastapi import Depends

from api.db import Database, connect, database_url_from_env
from api.errors import ApiError
from api.pipeline.config import PipelineConfig, load_pipeline_config
from api.service_config import ServiceConfig, load_service_config


@lru_cache
def get_service_config() -> ServiceConfig:
    return load_service_config()


async def _connection_slot() -> AsyncIterator[None]:
    """占一個連線名額直到連線關閉；本身不做事，名額由 _CONNECTION_SLOT 控管。"""
    yield


# 各路由各自宣告 Depends(get_database)，而每個 Depends 物件各有一份上限，故上限須放在這個唯一的
# 子相依。超出上限的請求在事件迴圈上等待，不占用工作執行緒。
# scope="function" 使回應送出前就歸還名額，接收緩慢的呼叫端不會占住連線；
# 因此各路由也須宣告 Depends(get_database, scope="function")，漏寫時 FastAPI 在啟動時即報錯
_CONNECTION_SLOT = Depends(
    _connection_slot,
    scope="function",
    max_concurrency=get_service_config().database.max_connections,
)


def get_database(slot: Annotated[None, _CONNECTION_SLOT] = None) -> Iterator[Database]:
    """每個請求各用一條連線，結束時一律關閉。"""
    try:
        database = connect(database_url_from_env())
    except psycopg.OperationalError:
        # from None：原始訊息含主機等連線資訊，不往外傳遞
        raise ApiError(503, "database_unavailable", "目前無法連線資料庫，請稍後再試") from None
    try:
        config = get_service_config().database
        database.set_timeouts(
            statement_s=config.statement_timeout_s, lock_s=config.lock_timeout_s
        )
        yield database
    finally:
        database.close()


@lru_cache
def get_pipeline_config() -> PipelineConfig:
    return load_pipeline_config()
