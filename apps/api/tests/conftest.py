import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.db import Database, apply_migrations, connect
from api.dependencies import get_database
from api.main import create_app


@contextmanager
def _migrated_database(dialect: str, directory: Path) -> Iterator[Database]:
    if dialect == "sqlite":
        sqlite_database = connect(f"sqlite:///{directory / 'test.db'}")
        apply_migrations(sqlite_database)
        try:
            yield sqlite_database
        finally:
            sqlite_database.close()
        return

    # 只認 TEST_DATABASE_URL，避免測試誤碰正式資料庫
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        if os.environ.get("REQUIRE_POSTGRES_TESTS") == "1":
            pytest.fail("REQUIRE_POSTGRES_TESTS=1 但未設定 TEST_DATABASE_URL")
        pytest.skip("未設定 TEST_DATABASE_URL")
    schema = f"test_{uuid.uuid4().hex}"
    admin = connect(url)
    admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        postgresql_database = connect(url, search_path=schema)
        try:
            apply_migrations(postgresql_database)
            yield postgresql_database
        finally:
            postgresql_database.close()
    finally:
        admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
        admin.close()


@pytest.fixture(params=["sqlite", "postgresql"])
def database(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Database]:
    """已套用 migration 的空資料庫，兩種方言各跑一次。"""
    with _migrated_database(request.param, tmp_path) as migrated:
        yield migrated


@pytest.fixture(scope="module", params=["sqlite", "postgresql"])
def module_database(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Database]:
    """整個模組共用一個資料庫，供只讀測試重複使用同一次匯入的結果。"""
    with _migrated_database(request.param, tmp_path_factory.mktemp("shared")) as migrated:
        yield migrated


@contextmanager
def _api_client(database: Database) -> Iterator[TestClient]:
    app = create_app()
    # 覆寫後由資料庫 fixture 負責關閉連線
    app.dependency_overrides[get_database] = lambda: database
    # 不以 context manager 進入，避免執行 lifespan 去連 DATABASE_URL
    client = TestClient(app, base_url="http://localhost", raise_server_exceptions=False)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def client(database: Database) -> Iterator[TestClient]:
    """連到 database fixture 的測試用戶端。"""
    with _api_client(database) as api_client:
        yield api_client


@pytest.fixture(scope="module")
def module_client(module_database: Database) -> Iterator[TestClient]:
    """連到 module_database fixture 的測試用戶端。"""
    with _api_client(module_database) as api_client:
        yield api_client
