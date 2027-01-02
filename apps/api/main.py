"""API 應用程式組裝。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from api.db import apply_migrations, connect, database_url_from_env
from api.errors import error_responses, register_error_handlers
from api.hosts import HostGuardMiddleware, allowed_hosts_from_env
from api.readiness import HealthStatus, readyz
from api.routes import (
    ais_sources,
    dashboard,
    detections,
    evaluation,
    events,
    fusion,
    ingest,
    models,
    ontology,
    pipeline,
    quality,
    quarantine,
    replay,
    stations,
    vessels,
    workflow,
)

APP_VERSION = "1.0.2"

_API_MODULES = (
    ingest,
    pipeline,
    quality,
    evaluation,
    vessels,
    detections,
    events,
    stations,
    models,
    dashboard,
    quarantine,
    ais_sources,
    ontology,
    fusion,
    workflow,
    replay,
)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    # 啟動即套用 migration：API 不應依賴使用者先跑過 CLI；失敗時寧可無法啟動
    database = connect(database_url_from_env())
    try:
        apply_migrations(database)
    finally:
        database.close()
    yield


# async：不占用工作執行緒，執行緒全被資料庫請求占住時 healthcheck 仍能回應
async def healthz() -> HealthStatus:
    return HealthStatus()


def create_app() -> FastAPI:
    # 關閉斜線轉址：多打或少打斜線應得到統一格式的 404，而非 307
    app = FastAPI(
        title="Harbor Signal Platform API",
        version=APP_VERSION,
        lifespan=_lifespan,
        redirect_slashes=False,
    )
    register_error_handlers(app)
    # 在組裝時就讀取設定：middleware 要到第一個請求才建立，設定錯誤必須讓啟動直接失敗
    app.add_middleware(HostGuardMiddleware, allowed_hosts=allowed_hosts_from_env())
    # 供容器 healthcheck 使用；web 服務需待此端點通過後才啟動
    app.get("/healthz", responses=error_responses("host_not_allowed", "internal_error"))(healthz)
    # 回報資料庫是否可查詢；與僅代表行程存活的 /healthz 分開
    app.get(
        "/readyz",
        responses=error_responses("host_not_allowed", "internal_error", "database_unavailable"),
    )(readyz)
    for module in _API_MODULES:
        app.include_router(module.router, prefix="/api")
    return app


app = create_app()
