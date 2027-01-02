"""執行期角色的權限。

需要角色與權限的測試只能在 PostgreSQL 執行，且 TEST_DATABASE_URL 須為超級使用者：
每個測試各自建立獨立的資料庫與角色，結束時刪除。
"""

import os
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote, urlencode

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from api import db_setup
from api.db import Database, apply_migrations, connect
from api.db_roles import (
    _PROTECTED_TABLES,
    RUNTIME_PRIVILEGES,
    configure_runtime_role,
    ensure_test_database,
)
from api.dependencies import get_database
from api.main import create_app
from api.pipeline.config import PipelineConfig, load_pipeline_config
from api.pipeline.messages import RawBatch
from api.pipeline.runner import rerun_batch, run_pipeline
from api.tests.factories import (
    ais,
    heartbeat,
    make_batch,
    message,
    rerun_counts,
    rf,
    table_counts,
)

CONFIG = load_pipeline_config()
# 各受保護資料表用於驗證 UPDATE 權限被拒的欄位，須與 _PROTECTED_TABLES 保持一致
_PROTECTED_UPDATE_COLUMNS: Final[Mapping[str, str]] = {
    "raw_messages": "payload",
    "event_dispositions": "note",
    "track_lineage_events": "reason",
    "fusion_inference_records": "model_name",
    "workflow_audit_log": "reason",
    "ais_mode_audit_log": "reason",
}
# 含網址與 SQL 的特殊字元，確認密碼不需要任何人工跳脫
_PASSWORD = "first p@ss %?&#'\\"
_CHANGED_PASSWORD = "second:/p@ss +="
_RECEIVED = "2026-01-01T06:00:05.000Z"


def _strict(config: PipelineConfig) -> PipelineConfig:
    """讓每個來源各有一筆原本有效的訊息改判為隔離。"""
    return replace(
        config, sog_max=11.0, signal_strength_dbm_max=-75.0, clock_offset_max_ms=1_000
    )


def _scenario(directory: Path) -> RawBatch:
    """有效、隔離與產生事件（dark_target、station_degraded）的訊息各若干。"""
    dark = rf(
        timestamp="2026-01-01T05:00:00Z",
        signal_strength_dbm=-70.0,
        estimated_lat=12.0,
        estimated_lon=22.0,
    )
    heartbeats = [
        message(
            "heartbeat",
            heartbeat(
                timestamp=f"2026-01-01T05:0{minute}:00Z", status="degraded", clock_offset_ms=2000
            ),
            _RECEIVED,
        )
        for minute in range(3)
    ]
    return make_batch(
        directory,
        [
            message("ais", ais(), _RECEIVED),
            message("ais", ais(mmsi="bad"), _RECEIVED),
            message("rf", dark, _RECEIVED),
            *heartbeats,
        ],
    )


def test_scenario_moves_messages_into_and_out_of_quarantine(
    database: Database, tmp_path: Path
) -> None:
    """不需超級使用者即可確認：下方以受限角色執行的情境確實涵蓋每一種寫入。"""
    batch = _scenario(tmp_path)
    run_pipeline(database, batch, CONFIG)
    before = rerun_counts(database)
    typed = ("ais_positions", "rf_detections", "station_heartbeats")

    rerun_batch(database, batch.batch_id, _strict(CONFIG))
    strict = rerun_counts(database)
    rerun_batch(database, batch.batch_id, CONFIG)

    assert [before[name] for name in typed] == [1, 1, 3]
    assert [strict[name] for name in typed] == [0, 0, 0]
    assert (before["quarantine"], strict["quarantine"]) == (1, 6)
    assert (before["vessels"], strict["vessels"]) == (1, 0)
    assert rerun_counts(database) == before
    types = database.fetch_all("SELECT DISTINCT event_type FROM events")
    assert {row["event_type"] for row in types} >= {"dark_target", "station_degraded"}


def test_every_table_has_runtime_privileges(tmp_path: Path) -> None:
    database = connect(f"sqlite:///{tmp_path / 'tables.db'}")
    try:
        apply_migrations(database)
        rows = database.fetch_all(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    finally:
        database.close()

    # 新增 migration 卻沒有授權時，執行期角色完全讀不到新資料表
    assert set(RUNTIME_PRIVILEGES) == {row["name"] for row in rows}


@pytest.mark.parametrize("table", _PROTECTED_TABLES)
def test_protected_tables_are_append_only(table: str) -> None:
    assert set(RUNTIME_PRIVILEGES[table]) == {"SELECT", "INSERT"}


def test_protected_update_columns_match_schema(tmp_path: Path) -> None:
    # 防止新增受保護資料表或欄位改名時，執行期權限測試漏測或因語法錯誤而誤報
    assert set(_PROTECTED_UPDATE_COLUMNS) == set(_PROTECTED_TABLES)
    database = connect(f"sqlite:///{tmp_path / 'protected_columns.db'}")
    try:
        apply_migrations(database)
        for table, column in _PROTECTED_UPDATE_COLUMNS.items():
            columns = {row["name"] for row in database.fetch_all(f"PRAGMA table_info({table})")}
            assert column in columns, f"{table}.{column} 不存在於 migration 後的 schema"
    finally:
        database.close()


def test_roles_require_postgresql(tmp_path: Path) -> None:
    database = connect(f"sqlite:///{tmp_path / 'roles.db'}")
    try:
        with pytest.raises(RuntimeError, match="PostgreSQL"):
            configure_runtime_role(database, "harbor_app", "x")
        with pytest.raises(RuntimeError, match="PostgreSQL"):
            ensure_test_database(database, "harbor_test", "harbor_app")
        with pytest.raises(RuntimeError, match="PostgreSQL"):
            database.encrypt_role_password("harbor_app", "x")
    finally:
        database.close()


def _url(base: str, **overrides: str) -> str:
    """以參數形式組網址，帳號、密碼與資料庫名稱含特殊字元時也不會解析錯誤。"""
    parameters = conninfo_to_dict(base) | overrides
    return "postgresql://?" + urlencode(parameters, safe="", quote_via=quote)


def _superuser_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    reason = "未設定 TEST_DATABASE_URL"
    if url:
        database = connect(url)
        try:
            rows = database.fetch_all("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        finally:
            database.close()
        if rows[0]["rolsuper"]:
            return url
        reason = "TEST_DATABASE_URL 的帳號不是超級使用者"
    if os.environ.get("REQUIRE_POSTGRES_TESTS") == "1":
        pytest.fail(f"REQUIRE_POSTGRES_TESTS=1 但{reason}")
    pytest.skip(reason)


@dataclass
class Sandbox:
    """一個拋棄式資料庫，以及在其中使用、結束時要刪除的角色與資料庫。"""

    name: str
    url: str
    admin: Database
    role: str
    roles: list[str] = field(default_factory=list)
    databases: list[str] = field(default_factory=list)

    def new_role(self, label: str, options: str = "") -> str:
        name = f"{self.role}_{label}"
        self.roles.append(name)
        self.admin.execute(f'CREATE ROLE "{name}" {options}')
        return name

    @contextmanager
    def login(
        self, password: str = _PASSWORD, database: str | None = None
    ) -> Iterator[Database]:
        url = _url(self.url, dbname=database or self.name, user=self.role, password=password)
        connection = connect(url)
        try:
            yield connection
        finally:
            connection.close()


@pytest.fixture
def sandbox() -> Iterator[Sandbox]:
    url = _superuser_url()
    suffix = uuid.uuid4().hex[:12]
    name, role = f"test_roles_{suffix}", f"test_runtime_{suffix}"
    # 測試中另外建立的角色會加入同一份清單，結束時一併刪除
    roles = [role]
    server = connect(url)
    try:
        server.execute(f'CREATE DATABASE "{name}"')
        try:
            admin = connect(_url(url, dbname=name))
            created = Sandbox(name, _url(url, dbname=name), admin, role, roles=roles)
            try:
                apply_migrations(admin)
                yield created
            finally:
                for existing in _existing_roles(admin, created.roles):
                    admin.execute(f'DROP OWNED BY "{existing}"')
                admin.close()
                # 角色擁有的資料庫須先刪除，角色才刪得掉
                for database in created.databases:
                    server.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        finally:
            server.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
            for created_role in roles:
                server.execute(f'DROP ROLE IF EXISTS "{created_role}"')
    finally:
        server.close()


def _existing_roles(database: Database, names: list[str]) -> list[str]:
    return [
        name
        for name in names
        if database.fetch_all(
            "SELECT 1 AS present FROM pg_roles WHERE rolname = CAST(? AS TEXT)", (name,)
        )
    ]


def _rows(database: Database) -> dict[str, list[dict[str, Any]]]:
    return {
        table: database.fetch_all(
            f"SELECT CAST(t AS TEXT) AS content FROM {table} t ORDER BY 1"
        )
        for table in RUNTIME_PRIVILEGES
    }


def _attributes(database: Database, role: str) -> list[dict[str, Any]]:
    # 到期時間轉成文字：psycopg 無法載入 infinity
    return database.fetch_all(
        "SELECT rolsuper, rolcanlogin, rolcreatedb, rolcreaterole, rolconnlimit, rolpassword,"
        " CAST(rolvaliduntil AS TEXT) AS valid_until"
        " FROM pg_authid WHERE rolname = CAST(? AS TEXT)",
        (role,),
    )


def _settings(database: Database, role: str) -> list[dict[str, Any]]:
    return database.fetch_all(
        "SELECT s.setdatabase, CAST(s.setconfig AS TEXT) AS config FROM pg_db_role_setting s"
        " JOIN pg_roles r ON r.oid = s.setrole WHERE r.rolname = CAST(? AS TEXT) ORDER BY 1",
        (role,),
    )


def _catalog(database: Database, role: str) -> list[list[dict[str, Any]]]:
    """角色屬性、設定與授權；拒絕時這些都不可改變。"""
    return [
        _attributes(database, role),
        _settings(database, role),
        database.fetch_all(
            "SELECT CAST(datacl AS TEXT) AS acl FROM pg_database"
            " WHERE datname = current_database()"
        ),
        database.fetch_all(
            "SELECT CAST(nspacl AS TEXT) AS acl FROM pg_namespace WHERE nspname = 'public'"
        ),
        database.fetch_all(
            "SELECT relname, CAST(relacl AS TEXT) AS acl FROM pg_class"
            " WHERE relnamespace = CAST('public' AS regnamespace) ORDER BY relname"
        ),
    ]


def _verifier(sandbox: Sandbox) -> str:
    rows = sandbox.admin.fetch_all(
        "SELECT rolpassword FROM pg_authid WHERE rolname = CAST(? AS TEXT)", (sandbox.role,)
    )
    return str(rows[0]["rolpassword"])


def _current_user(database: Database) -> str:
    return str(database.fetch_all("SELECT current_user AS name")[0]["name"])


def _database_owner(database: Database, name: str) -> str:
    rows = database.fetch_all(
        "SELECT pg_get_userbyid(datdba) AS owner FROM pg_database"
        " WHERE datname = CAST(? AS TEXT)",
        (name,),
    )
    return str(rows[0]["owner"])


def _excess_rights(database: Database, role: str) -> dict[str, Any]:
    return database.fetch_all(
        "SELECT has_table_privilege(CAST(? AS NAME), 'raw_messages', 'DELETE') AS raw_delete,"
        " has_column_privilege(CAST(? AS NAME), 'event_dispositions', 'note', 'UPDATE')"
        " AS note_update,"
        " has_schema_privilege(CAST(? AS NAME), 'public', 'CREATE') AS schema_create,"
        " has_database_privilege(CAST(? AS NAME), current_database(), 'CREATE')"
        " AS database_create",
        (role, role, role, role),
    )[0]


def test_reconfiguring_keeps_rows_and_applies_the_new_password(
    sandbox: Sandbox, tmp_path: Path
) -> None:
    run_pipeline(sandbox.admin, _scenario(tmp_path), CONFIG)
    before = _rows(sandbox.admin)

    for _ in range(2):
        configure_runtime_role(sandbox.admin, sandbox.role, _PASSWORD)

    assert _rows(sandbox.admin) == before
    with sandbox.login() as runtime:
        assert _current_user(runtime) == sandbox.role
    first = _verifier(sandbox)
    assert first.startswith("SCRAM-SHA-256$")

    # 被改過的角色也要在重跑時修復
    admin, role = sandbox.admin, sandbox.role
    for statement in (
        f'ALTER ROLE "{role}" NOLOGIN CREATEDB VALID UNTIL \'2000-01-01\' CONNECTION LIMIT 0',
        f'ALTER ROLE "{role}" SET statement_timeout = \'1ms\'',
        f'ALTER ROLE "{role}" IN DATABASE "{sandbox.name}" SET search_path = \'nowhere\'',
        f'GRANT DELETE ON raw_messages TO "{role}"',
        f'GRANT UPDATE (note) ON event_dispositions TO "{role}"',
        f'GRANT CREATE ON SCHEMA public TO "{role}"',
        f'GRANT CREATE ON DATABASE "{sandbox.name}" TO "{role}"',
    ):
        admin.execute(statement)
    assert len(_settings(admin, role)) == 2
    assert all(_excess_rights(admin, role).values())

    configure_runtime_role(admin, role, _CHANGED_PASSWORD)

    assert _verifier(sandbox) != first
    attributes = _attributes(admin, role)[0]
    assert (
        attributes["rolcanlogin"],
        attributes["rolcreatedb"],
        attributes["valid_until"],
        attributes["rolconnlimit"],
    ) == (True, False, "infinity", -1)
    assert _settings(admin, role) == []
    assert not any(_excess_rights(admin, role).values())
    with sandbox.login(_CHANGED_PASSWORD) as runtime:
        assert _current_user(runtime) == sandbox.role
    assert _rows(sandbox.admin) == before


def test_runtime_role_runs_the_application_but_cannot_rewrite_history(
    sandbox: Sandbox, tmp_path: Path
) -> None:
    configure_runtime_role(sandbox.admin, sandbox.role, _PASSWORD)
    batch = _scenario(tmp_path)
    admin_name = _current_user(sandbox.admin)

    with sandbox.login() as runtime:
        assert apply_migrations(runtime) == []
        run_pipeline(runtime, batch, CONFIG)
        run_pipeline(runtime, batch, CONFIG)
        rerun_batch(runtime, batch.batch_id, _strict(CONFIG))
        assert table_counts(runtime)["quarantine"] == 6
        rerun_batch(runtime, batch.batch_id, CONFIG)
        assert table_counts(runtime)["quarantine"] == 1

        app = create_app()
        app.dependency_overrides[get_database] = lambda: runtime
        client = TestClient(app, base_url="http://localhost")
        event_id = client.get("/api/events").json()["items"][0]["event_id"]
        response = client.post(
            f"/api/events/{event_id}/disposition",
            json={
                "status": "confirmed",
                "expected_status": "pending",
                "operator_role": "duty_operator",
            },
        )
        client.close()
        assert response.status_code == 201

        before = _rows(sandbox.admin)
        statements = [
            *(
                f"UPDATE {table} SET {_PROTECTED_UPDATE_COLUMNS[table]}"
                f" = {_PROTECTED_UPDATE_COLUMNS[table]}"
                for table in _PROTECTED_TABLES
            ),
            *(f"DELETE FROM {table}" for table in _PROTECTED_TABLES),
            *(f"TRUNCATE {table}" for table in _PROTECTED_TABLES),
            *(f"ALTER TABLE {table} DISABLE TRIGGER ALL" for table in _PROTECTED_TABLES),
            "SET session_replication_role = 'replica'",
            f'SET ROLE "{admin_name}"',
            "CREATE TABLE privilege_probe (id INTEGER)",
        ]
        for statement in statements:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with runtime.transaction():
                    runtime.execute(statement)
        assert _rows(sandbox.admin) == before

        # 結構落後時，執行期角色無法自行升級，須得到明確的指示
        sandbox.admin.execute(
            "DELETE FROM schema_migrations WHERE version = ?", ("0008_disposition_evidence",)
        )
        with pytest.raises(RuntimeError, match="python -m api.db_setup"):
            apply_migrations(runtime)


@pytest.mark.parametrize("case", ["current", "superuser", "owner", "member"])
def test_unsuitable_role_is_refused_without_changes(sandbox: Sandbox, case: str) -> None:
    admin = sandbox.admin
    if case == "current":
        role, reason = _current_user(admin), "管理帳號"
    elif case == "superuser":
        role, reason = sandbox.new_role("super", "SUPERUSER"), "超級使用者"
    elif case == "owner":
        role, reason = sandbox.new_role("owner"), "擁有資料庫物件"
        admin.execute("CREATE TABLE owned_elsewhere (id INTEGER)")
        admin.execute(f'ALTER TABLE owned_elsewhere OWNER TO "{role}"')
    else:
        role, reason = sandbox.new_role("member"), "成員"
        group = sandbox.new_role("group")
        admin.execute(f'GRANT "{group}" TO "{role}"')
    before = _catalog(admin, role)

    with pytest.raises(RuntimeError, match=reason):
        configure_runtime_role(admin, role, _PASSWORD)

    assert _catalog(admin, role) == before


@pytest.mark.parametrize("role", ["", "a" * 64, "pg_runtime"])
def test_invalid_role_name_is_refused(sandbox: Sandbox, role: str) -> None:
    before = _catalog(sandbox.admin, role)

    with pytest.raises(RuntimeError, match="角色名稱"):
        configure_runtime_role(sandbox.admin, role, _PASSWORD)

    assert _catalog(sandbox.admin, role) == before


@pytest.mark.parametrize("privilege", ["UPDATE ON raw_messages", "CREATE ON SCHEMA public"])
def test_rights_through_public_fail_verification(sandbox: Sandbox, privilege: str) -> None:
    # schema 的 CREATE 會由設定流程收回，資料表權限則須靠最後的確認擋下
    sandbox.admin.execute(f"GRANT {privilege} TO PUBLIC")

    if "SCHEMA" in privilege:
        configure_runtime_role(sandbox.admin, sandbox.role, _PASSWORD)
        with sandbox.login() as runtime:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                runtime.execute("CREATE TABLE privilege_probe (id INTEGER)")
    else:
        with pytest.raises(RuntimeError, match="仍可改寫 raw_messages"):
            configure_runtime_role(sandbox.admin, sandbox.role, _PASSWORD)
        assert _existing_roles(sandbox.admin, [sandbox.role]) == []


def test_database_create_through_public_fails_verification(sandbox: Sandbox) -> None:
    sandbox.admin.execute(f'GRANT CREATE ON DATABASE "{sandbox.name}" TO PUBLIC')

    with pytest.raises(RuntimeError, match="建立物件"):
        configure_runtime_role(sandbox.admin, sandbox.role, _PASSWORD)

    assert _existing_roles(sandbox.admin, [sandbox.role]) == []


def test_replication_role_parameter_right_fails_verification(sandbox: Sandbox) -> None:
    configure_runtime_role(sandbox.admin, sandbox.role, _PASSWORD)
    # 參數權限屬於整個叢集，只授予本測試的角色並在結束前收回
    parameter = "SET ON PARAMETER session_replication_role"
    sandbox.admin.execute(f'GRANT {parameter} TO "{sandbox.role}"')
    try:
        with pytest.raises(
            RuntimeError, match="REVOKE SET ON PARAMETER session_replication_role FROM"
        ):
            configure_runtime_role(sandbox.admin, sandbox.role, _PASSWORD)
    finally:
        sandbox.admin.execute(f'REVOKE {parameter} FROM "{sandbox.role}"')


@pytest.mark.parametrize("case", ["admin_owned", "template"])
def test_database_that_must_not_change_hands_is_refused(sandbox: Sandbox, case: str) -> None:
    admin = sandbox.admin
    configure_runtime_role(admin, sandbox.role, _PASSWORD)
    name = f"{sandbox.name}_{case}"
    sandbox.databases.append(name)
    if case == "template":
        owner = sandbox.new_role("previous")
        admin.execute(f'CREATE DATABASE "{name}" OWNER "{owner}" IS_TEMPLATE true')
    else:
        owner = _current_user(admin)
        admin.execute(f'CREATE DATABASE "{name}"')

    try:
        with pytest.raises(RuntimeError, match="範本或由超級使用者擁有.*RENAME TO"):
            ensure_test_database(admin, name, sandbox.role)
        assert _database_owner(admin, name) == owner
    finally:
        # 範本資料庫無法刪除，清理前須取消標記
        admin.execute(f'ALTER DATABASE "{name}" IS_TEMPLATE false')


def test_previous_runtime_roles_database_is_transferred(sandbox: Sandbox) -> None:
    configure_runtime_role(sandbox.admin, sandbox.role, _PASSWORD)
    previous = sandbox.new_role("previous")
    name = f"{sandbox.name}_previous"
    sandbox.databases.append(name)
    sandbox.admin.execute(f'CREATE DATABASE "{name}" OWNER "{previous}"')

    assert ensure_test_database(sandbox.admin, name, sandbox.role) == previous

    assert _database_owner(sandbox.admin, name) == sandbox.role
    assert ensure_test_database(sandbox.admin, name, sandbox.role) is None


def test_setup_command_gives_up_on_a_held_lock(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", sandbox.url)
    monkeypatch.setenv("APP_DB_USER", sandbox.role)
    monkeypatch.setenv("APP_DB_PASSWORD", _PASSWORD)
    monkeypatch.delenv("TEST_DATABASE_NAME", raising=False)
    monkeypatch.setattr(db_setup, "_LOCK_TIMEOUT_S", 1)
    holder = connect(sandbox.url)
    try:
        with holder.blocking_lock("runtime_role"):
            assert db_setup.main() == 2
    finally:
        holder.close()

    assert "等待資料庫鎖超過 1 秒" in capsys.readouterr().err


def test_setup_command_prepares_role_and_test_database(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    test_database = f"{sandbox.name}_test"
    sandbox.databases.append(test_database)
    monkeypatch.setenv("DATABASE_URL", sandbox.url)
    monkeypatch.setenv("APP_DB_USER", sandbox.role)
    monkeypatch.setenv("APP_DB_PASSWORD", _PASSWORD)
    monkeypatch.setenv("TEST_DATABASE_NAME", test_database)

    assert [db_setup.main(), db_setup.main()] == [0, 0]

    output = capsys.readouterr()
    assert _PASSWORD not in output.out + output.err
    # README 的測試指令依賴這一點：執行期角色可在自己的測試資料庫建立 schema
    with sandbox.login(database=test_database) as runtime:
        runtime.execute("CREATE SCHEMA probe")
    with pytest.raises(RuntimeError, match="同名"):
        ensure_test_database(sandbox.admin, sandbox.name, sandbox.role)
    with pytest.raises(RuntimeError, match="63"):
        ensure_test_database(sandbox.admin, "a" * 64, sandbox.role)

    monkeypatch.setenv("APP_DB_USER", _current_user(sandbox.admin))
    assert db_setup.main() == 2
