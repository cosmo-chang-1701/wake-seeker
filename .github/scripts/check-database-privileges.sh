#!/usr/bin/env bash
# 對執行中的 Compose 堆疊檢查資料庫最小權限；須在 repo 根目錄執行。
# 用法：check-database-privileges.sh
set -euo pipefail

fail() {
  echo "資料庫權限檢查失敗：$*" >&2
  exit 1
}

# container_environment <容器>；每行一個「名稱=值」，內容含密碼，不可輸出
container_environment() {
  docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$1" ||
    fail "無法查詢容器的環境變數"
}

# container_env <容器> <變數名稱>；印出容器實際設定的值，呼叫端不可輸出密碼
container_env() {
  local entries
  # 命令替換內不套用 set -e，查詢失敗須明確結束
  entries="$(container_environment "$1")" || exit 1
  sed -n "s/^$2=//p" <<< "$entries"
}

# 服務只能有一個容器，否則檢查的對象不明確
container_of() {
  local containers
  containers="$(docker compose ps --all --quiet "$1")" || fail "無法查詢 $1 的容器"
  [[ -n "$containers" && "$containers" != *$'\n'* ]] || fail "$1 應有且僅有一個容器"
  printf '%s' "$containers"
}

db="$(container_of db)"
admin_user="$(container_env "$db" POSTGRES_USER)"
admin_password="$(container_env "$db" POSTGRES_PASSWORD)"
[[ -n "$admin_user" && -n "$admin_password" ]] || fail "讀不到 db 容器的管理帳號設定"

# 檢查實際套用到容器的設定，而非只看 compose 檔
for service in api demo-data; do
  container="$(container_of "$service")"
  user="$(container_env "$container" PGUSER)"
  password="$(container_env "$container" PGPASSWORD)"
  [[ -n "$user" && -n "$password" ]] || fail "${service} 未設定 PGUSER 或 PGPASSWORD"
  [[ "$user" != "$admin_user" ]] || fail "${service} 使用了管理帳號"
  [[ "$password" != "$admin_password" ]] || fail "${service} 持有管理帳號的密碼"

  # 網址可以自帶帳密而蓋過 PG* 變數，故一併檢查；訊息不可帶出內容
  url="$(container_env "$container" DATABASE_URL)"
  [[ "$url" == "postgresql://" ]] || fail "${service} 的 DATABASE_URL 應僅為 postgresql://"
  # 沒有主機段就沒有帳密，沒有查詢參數就無法另外指定 user 或 password
  url="$(container_env "$container" TEST_DATABASE_URL)"
  [[ -z "$url" || "$url" =~ ^postgresql:///[^?#]*$ ]] ||
    fail "${service} 的 TEST_DATABASE_URL 不可指定主機、帳號、密碼或其他參數"
  entries="$(container_environment "$container")"
  if grep -qE '^POSTGRES_(USER|PASSWORD)=' <<< "$entries"; then
    fail "${service} 不應有 POSTGRES_USER 或 POSTGRES_PASSWORD"
  fi
done

# 以 api 容器本身的環境連線，實際嘗試每一種應被拒絕的操作
docker compose exec -T api python - "$admin_user" <<'PY' || fail "執行期角色的權限不符預期"
import sys

import psycopg

from api.db import connect, database_url_from_env
from api.db_roles import _PROTECTED_TABLES

# 各受保護資料表用於驗證 UPDATE 權限被拒的欄位，須與 _PROTECTED_TABLES 保持一致
UPDATE_COLUMNS: dict[str, str] = {
    "raw_messages": "payload",
    "event_dispositions": "note",
    "track_lineage_events": "reason",
    "fusion_inference_records": "model_name",
    "workflow_audit_log": "reason",
    "ais_mode_audit_log": "reason",
}
if set(UPDATE_COLUMNS) != set(_PROTECTED_TABLES):
    diff = sorted(set(UPDATE_COLUMNS) ^ set(_PROTECTED_TABLES))
    sys.exit(f"UPDATE_COLUMNS 與 _PROTECTED_TABLES 不一致：{', '.join(diff)}")
# 被拒絕的原因必須是權限不足；被 trigger 或外鍵擋下代表角色其實持有權限
INSUFFICIENT_PRIVILEGE = "42501"


class Rollback(Exception):
    pass


database = connect(database_url_from_env())
admin = database.fetch_all("SELECT quote_ident(CAST(? AS TEXT)) AS name", (sys.argv[1],))[0]["name"]

attributes = database.fetch_all(
    "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls,"
    " EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = r.oid) AS has_membership"
    " FROM pg_roles r WHERE rolname = current_user"
)[0]
excessive = [name for name, enabled in attributes.items() if enabled]
if excessive:
    sys.exit(f"執行期角色具有不應有的屬性或成員資格：{'、'.join(excessive)}")
for table in _PROTECTED_TABLES:
    database.fetch_all(f"SELECT COUNT(*) AS total FROM {table}")

statements = [
    *(f"UPDATE {table} SET {UPDATE_COLUMNS[table]} = {UPDATE_COLUMNS[table]}" for table in _PROTECTED_TABLES),
    *(f"DELETE FROM {table}" for table in _PROTECTED_TABLES),
    *(f"TRUNCATE {table}" for table in _PROTECTED_TABLES),
    *(f"ALTER TABLE {table} DISABLE TRIGGER ALL" for table in _PROTECTED_TABLES),
    "SET session_replication_role = 'replica'",
    f"SET ROLE {admin}",
    "CREATE TABLE privilege_probe (id INTEGER)",
]
failures = []
for statement in statements:
    try:
        # 就算語句意外成功也回滾，檢查本身不可改動資料
        with database.transaction():
            database.execute(statement)
            raise Rollback
    except Rollback:
        failures.append(f"{statement}：未被拒絕")
    except psycopg.Error as error:
        if error.sqlstate != INSUFFICIENT_PRIVILEGE:
            failures.append(f"{statement}：預期 SQLSTATE 42501，實際為 {error.sqlstate}")
database.close()
if failures:
    sys.exit("\n".join(failures))
PY

echo "資料庫權限檢查通過"
