from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel


class HealthStatus(BaseModel):
    status: Literal["ok"] = "ok"


app = FastAPI(title="Harbor Signal Platform API")


# 供容器 healthcheck 使用；web 服務需待此端點通過後才啟動
@app.get("/healthz")
def healthz() -> HealthStatus:
    return HealthStatus()
