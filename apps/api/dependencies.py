"""端點共用的相依項目。"""

from collections.abc import Iterator
from functools import lru_cache

import psycopg

from api.db import Database, connect, database_url_from_env
from api.errors import ApiError
from api.pipeline.config import PipelineConfig, load_pipeline_config
from api.service_config import ServiceConfig, load_service_config


def get_database() -> Iterator[Database]:
    """每個請求各用一條連線，結束時一律關閉。"""
    try:
        database = connect(database_url_from_env())
    except psycopg.OperationalError:
        # from None：原始訊息含主機等連線資訊，不往外傳遞
        raise ApiError(503, "database_unavailable", "目前無法連線資料庫，請稍後再試") from None
    try:
        yield database
    finally:
        database.close()


@lru_cache
def get_service_config() -> ServiceConfig:
    return load_service_config()


@lru_cache
def get_pipeline_config() -> PipelineConfig:
    return load_pipeline_config()
