"""執行期資料庫角色與測試資料庫的設定（僅 PostgreSQL）。

api 與 demo-data 使用非超級使用者且不擁有任何物件的角色：原始資料與稽核紀錄的
唯讀保護是 trigger，超級使用者或資料表擁有者可以直接停用它。
"""

from collections.abc import Mapping
from typing import Final

from api.db import Database

_APPEND: Final = ("SELECT", "INSERT")
_UPSERT: Final = ("SELECT", "INSERT", "UPDATE")
_REPLACE: Final = ("SELECT", "INSERT", "DELETE")
_MUTABLE: Final = ("SELECT", "INSERT", "UPDATE", "DELETE")

# 依各資料表實際的寫入語句授權；未列出的資料表執行期角色完全無法存取，
# 新增 migration 時須同步補上（tests/test_db_roles.py 會比對）
RUNTIME_PRIVILEGES: Final[Mapping[str, tuple[str, ...]]] = {
    # 版本紀錄只由管理帳號寫入
    "schema_migrations": ("SELECT",),
    "raw_messages": _APPEND,
    "event_dispositions": _APPEND,
    "ingest_batches": _APPEND,
    "pipeline_runs": _APPEND,
    "inference_records": _APPEND,
    "fusion_inference_records": _APPEND,
    "track_lineage_events": _APPEND,
    "workflow_audit_log": _APPEND,
    "ais_mode_audit_log": _APPEND,
    "normalized_messages": _UPSERT,
    "deduped_messages": _UPSERT,
    "correlations": _UPSERT,
    "events": _UPSERT,
    "emitters": _UPSERT,
    "ontology_stations": _UPSERT,
    "detections": _UPSERT,
    "tracks": _UPSERT,
    "track_associations": _UPSERT,
    "assets": _UPSERT,
    "tasks": _UPSERT,
    "fusion_feature_records": _UPSERT,
    "fusion_predictions": _UPSERT,
    "fusion_anomalies": _UPSERT,
    "workflow_cases": _UPSERT,
    "action_plans": _UPSERT,
    "ais_runtime_settings": _UPSERT,
    "quarantine": _REPLACE,
    "quarantine_reasons": _REPLACE,
    "ais_enrichments": _REPLACE,
    "rf_enrichments": _REPLACE,
    "features": _REPLACE,
    "event_correlations": _REPLACE,
    "ais_positions": _MUTABLE,
    "rf_detections": _MUTABLE,
    "station_heartbeats": _MUTABLE,
    "vessels": _MUTABLE,
}
# 內容一經寫入即不可變更的資料表，設定完成後須確認沒有任何途徑取得改寫權限
_PROTECTED_TABLES: Final = (
    "raw_messages",
    "event_dispositions",
    "track_lineage_events",
    "fusion_inference_records",
    "workflow_audit_log",
    "ais_mode_audit_log",
)
# PostgreSQL 識別字上限（位元組）；超過者會被默默截斷，可能指向另一個角色或資料庫
_MAX_IDENTIFIER_BYTES: Final = 63


def configure_runtime_role(database: Database, role: str, password: str) -> None:
    """建立或修復執行期角色，並將目前 schema 的權限重設為 RUNTIME_PRIVILEGES。

    可重複執行。整段在同一交易內：失敗時不留任何變更，執行中的 API 也不會看到權限空窗。
    呼叫端須自行避免同時執行，且 migration 須已套用。
    """
    _require_postgresql(database)
    with database.transaction():
        _check_role(database, role)
        current = database.fetch_all(
            "SELECT current_schema() AS schema_name, current_database() AS database_name"
        )[0]
        verifier = database.encrypt_role_password(role, password)
        # 角色與密碼語句不接受參數，跳脫交給伺服器，不在本地自行組引號
        quoted = database.fetch_all(
            "SELECT quote_ident(CAST(? AS TEXT)) AS role, quote_literal(CAST(? AS TEXT))"
            " AS verifier, quote_ident(current_schema()) AS schema_name,"
            " quote_ident(current_database()) AS database_name",
            (role, verifier),
        )[0]
        name = quoted["role"]
        schema, database_name = quoted["schema_name"], quoted["database_name"]

        if not database.fetch_all(
            "SELECT 1 AS present FROM pg_roles WHERE rolname = CAST(? AS TEXT)", (role,)
        ):
            database.execute(f"CREATE ROLE {name}")
        # 每次都重設全部屬性與密碼：重跑即可修復被改過的角色並套用新密碼
        database.execute(
            f"ALTER ROLE {name} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION"
            f" NOBYPASSRLS PASSWORD {quoted['verifier']}"
            " VALID UNTIL 'infinity' CONNECTION LIMIT -1"
        )
        # 角色層級的設定（例如 search_path、語句逾時）會讓應用程式行為改變，一併清除
        database.execute(f"ALTER ROLE {name} RESET ALL")
        database.execute(f"ALTER ROLE {name} IN DATABASE {database_name} RESET ALL")

        # 舊版本建立的資料庫可能仍讓 PUBLIC 在 schema 內建立物件
        database.execute(f"REVOKE CREATE ON SCHEMA {schema} FROM PUBLIC")
        # 先全部收回再授予，曾經多給的權限（含欄位層級）不會殘留
        database.execute(f"REVOKE ALL PRIVILEGES ON DATABASE {database_name} FROM {name}")
        # 預設由 PUBLIC 取得；明確授予，管理者收回 PUBLIC 的連線權限後角色仍能登入
        database.execute(f"GRANT CONNECT ON DATABASE {database_name} TO {name}")
        database.execute(f"REVOKE ALL PRIVILEGES ON SCHEMA {schema} FROM {name}")
        database.execute(f"REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA {schema} FROM {name}")
        database.execute(f"GRANT USAGE ON SCHEMA {schema} TO {name}")
        for table, privileges in RUNTIME_PRIVILEGES.items():
            database.execute(f"GRANT {', '.join(privileges)} ON {schema}.{table} TO {name}")

        _verify_restrictions(
            database, role, name, current["database_name"], current["schema_name"], schema
        )


def ensure_test_database(database: Database, name: str, owner: str) -> str | None:
    """建立（或改由 owner 擁有）供測試使用的獨立資料庫。

    僅在既有資料庫的擁有者確實改變時回傳原擁有者，否則回傳 None。
    測試需要建立 schema，不可因此讓執行期角色在正式資料庫取得 CREATE 權限。
    CREATE DATABASE 不能在交易內執行，呼叫端不得先開啟交易。
    """
    _require_postgresql(database)
    current = database.fetch_all("SELECT current_database() AS name")[0]["name"]
    if name == current:
        raise RuntimeError("測試資料庫不可與目前的資料庫同名")
    if len(name.encode("utf-8")) > _MAX_IDENTIFIER_BYTES:
        raise RuntimeError(f"測試資料庫名稱不可超過 {_MAX_IDENTIFIER_BYTES} 位元組")
    quoted = database.fetch_all(
        "SELECT quote_ident(CAST(? AS TEXT)) AS name, quote_ident(CAST(? AS TEXT)) AS owner",
        (name, owner),
    )[0]
    existing = database.fetch_all(
        "SELECT d.datistemplate AS is_template, r.rolsuper AS superuser_owned,"
        " r.rolname AS owner_name"
        " FROM pg_database d JOIN pg_roles r ON r.oid = d.datdba"
        " WHERE d.datname = CAST(? AS TEXT)",
        (name,),
    )
    if not existing:
        database.execute(f"CREATE DATABASE {quoted['name']} OWNER {quoted['owner']}")
        return None
    # 擁有者隱含 pg_database_owner 身分（含 public schema），不可藉改擁有者取得管理者的物件
    if existing[0]["is_template"] or existing[0]["superuser_owned"]:
        # 建議改名而非直接刪除：內容可能仍有人需要；改用其他 POSTGRES_DB 則會讓既有資料看似消失
        raise RuntimeError(
            f"資料庫 {name} 是範本或由超級使用者擁有，不可改由執行期角色擁有；請先將它改名"
            f"（ALTER DATABASE {quoted['name']} RENAME TO <新名稱>），確認不再需要後才刪除"
        )
    previous = str(existing[0]["owner_name"])
    if previous == owner:
        return None
    database.execute(f"ALTER DATABASE {quoted['name']} OWNER TO {quoted['owner']}")
    return previous


def _require_postgresql(database: Database) -> None:
    if database.dialect != "postgresql":
        raise RuntimeError("僅 PostgreSQL 有資料庫角色")


def _check_role(database: Database, role: str) -> None:
    """拒絕不應被改造成執行期角色的名稱；須在任何變更之前呼叫。"""
    if not role:
        raise RuntimeError("執行期角色名稱不可為空")
    if len(role.encode("utf-8")) > _MAX_IDENTIFIER_BYTES:
        raise RuntimeError(f"執行期角色名稱不可超過 {_MAX_IDENTIFIER_BYTES} 位元組")
    if role.startswith("pg_"):
        raise RuntimeError("執行期角色名稱不可以 pg_ 開頭（PostgreSQL 保留）")
    session = database.fetch_all(
        "SELECT current_user AS current_name, session_user AS session_name"
    )[0]
    if role in (session["current_name"], session["session_name"]):
        raise RuntimeError(f"執行期角色 {role} 不可與執行設定的管理帳號相同")
    # 既有角色若另有身分，降權會弄壞原本的用途，而擁有物件或成員資格又讓權限限制失效
    rows = database.fetch_all(
        "SELECT r.rolsuper AS is_superuser,"
        " EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = r.oid) AS is_member,"
        " (EXISTS (SELECT 1 FROM pg_class c WHERE c.relowner = r.oid)"
        " OR EXISTS (SELECT 1 FROM pg_proc p WHERE p.proowner = r.oid)"
        " OR EXISTS (SELECT 1 FROM pg_namespace n WHERE n.nspowner = r.oid)"
        " OR EXISTS (SELECT 1 FROM pg_database d"
        " WHERE d.datname = current_database() AND d.datdba = r.oid)) AS is_owner"
        " FROM pg_roles r WHERE r.rolname = CAST(? AS TEXT)",
        (role,),
    )
    if not rows:
        return
    for column, reason in (
        ("is_superuser", "是超級使用者"),
        ("is_member", "是其他角色的成員"),
        ("is_owner", "擁有資料庫物件"),
    ):
        if rows[0][column]:
            raise RuntimeError(f"既有角色 {role} {reason}，不可作為執行期角色；請改用其他名稱")


def _verify_restrictions(
    database: Database,
    role: str,
    quoted_role: str,
    database_name: str,
    schema: str,
    quoted_schema: str,
) -> None:
    """以實際生效的權限確認限制成立，經由 PUBLIC 取得者也會被查出。"""
    for table in _PROTECTED_TABLES:
        qualified = f"{quoted_schema}.{table}"
        row = database.fetch_all(
            "SELECT has_table_privilege(CAST(? AS NAME), CAST(? AS TEXT),"
            " 'UPDATE, DELETE, TRUNCATE, TRIGGER') AS table_write,"
            " has_any_column_privilege(CAST(? AS NAME), CAST(? AS TEXT), 'UPDATE')"
            " AS column_write",
            (role, qualified, role, qualified),
        )[0]
        if row["table_write"] or row["column_write"]:
            raise RuntimeError(
                f"角色 {role} 仍可改寫 {table}（可能經由 PUBLIC 取得權限），未套用任何變更"
            )
    # 資料庫的 CREATE 可另建 schema；session_replication_role 可讓 trigger 不觸發
    server = database.fetch_all(
        "SELECT has_database_privilege(CAST(? AS NAME), CAST(? AS TEXT), 'CREATE')"
        " AS database_create,"
        " has_parameter_privilege(CAST(? AS NAME), 'session_replication_role', 'SET')"
        " AS replication_role",
        (role, database_name, role),
    )[0]
    if server["database_create"]:
        raise RuntimeError(f"角色 {role} 仍可在資料庫 {database_name} 建立物件，未套用任何變更")
    if server["replication_role"]:
        raise RuntimeError(
            f"角色 {role} 仍可設定 session_replication_role，未套用任何變更；請由超級使用者執行 "
            f"REVOKE SET ON PARAMETER session_replication_role FROM {quoted_role}，"
            "若權限是授予 PUBLIC 則改為 FROM PUBLIC"
        )
    # has_schema_privilege 的 schema 參數是原始名稱，不解析引號
    created = database.fetch_all(
        "SELECT has_schema_privilege(CAST(? AS NAME), CAST(? AS TEXT), 'CREATE') AS granted",
        (role, schema),
    )[0]
    if created["granted"]:
        raise RuntimeError(f"角色 {role} 仍可在 schema {schema} 建立物件，未套用任何變更")
