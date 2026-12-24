import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from api.db import Database, apply_migrations, connect


@pytest.fixture(params=["sqlite", "postgresql"])
def database(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Database]:
    """已套用 migration 的空資料庫，兩種方言各跑一次。"""
    if request.param == "sqlite":
        sqlite_database = connect(f"sqlite:///{tmp_path / 'test.db'}")
        apply_migrations(sqlite_database)
        yield sqlite_database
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
