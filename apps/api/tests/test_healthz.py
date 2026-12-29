import asyncio

import anyio
import httpx2
import pytest
from fastapi.testclient import TestClient

from api.main import app


def test_healthz_returns_ok_without_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    response = TestClient(app, base_url="http://localhost").get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_healthz_needs_no_worker_thread() -> None:
    async def scenario() -> int:
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = 1
        # 占住唯一的執行緒名額：同步端點此時只能等待
        async with limiter:
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(transport=transport, base_url="http://localhost") as http:
                response = await asyncio.wait_for(http.get("/healthz"), timeout=5)
        return response.status_code

    assert asyncio.run(scenario()) == 200
