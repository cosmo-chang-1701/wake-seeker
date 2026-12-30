"""以管理帳號準備資料庫：套用 migration，並建立或更新執行期使用的受限角色。

用法：python -m api.db_setup。僅適用於 PostgreSQL，可重複執行。
環境變數：DATABASE_URL（管理帳號）、APP_DB_USER、APP_DB_PASSWORD，
以及選用的 TEST_DATABASE_NAME（由執行期角色擁有的測試資料庫）。

結束代碼：0 完成；2 設定或處理錯誤。
"""

import os
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict

from api.db import apply_migrations, connect, redact_connection_secrets
from api.db_roles import configure_runtime_role, ensure_test_database

EXIT_OK = 0
EXIT_ERROR = 2

_ROLE_LOCK = "runtime_role"
# 等待資料庫鎖的期限（秒）；經驗值，須容得下執行中的管線交易結束，又不讓啟動無限期停住
_LOCK_TIMEOUT_S = 60


def main() -> int:
    required = {
        name: os.environ.get(name, "")
        for name in ("DATABASE_URL", "APP_DB_USER", "APP_DB_PASSWORD")
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        print(f"錯誤：未設定環境變數 {'、'.join(missing)}", file=sys.stderr)
        return EXIT_ERROR
    url, role = required["DATABASE_URL"], required["APP_DB_USER"]
    # 須在連線前擋下：連線 SQLite 網址會直接建立檔案
    if not url.startswith("postgresql://"):
        print(
            "錯誤：db_setup 僅適用於 PostgreSQL，DATABASE_URL 須以 postgresql:// 開頭",
            file=sys.stderr,
        )
        return EXIT_ERROR
    password = required["APP_DB_PASSWORD"]
    # 兩者相同時，取得執行期密碼就等於取得管理帳號
    if password in _admin_passwords(url):
        print("錯誤：APP_DB_PASSWORD 不可與管理帳號的密碼相同", file=sys.stderr)
        return EXIT_ERROR
    test_database = os.environ.get("TEST_DATABASE_NAME", "")

    try:
        database = connect(url)
    except Exception as error:
        # 驅動程式的訊息可能回顯連線字串（含密碼），故只印例外類型
        print(f"錯誤：無法連線資料庫，未完成設定（{type(error).__name__}）", file=sys.stderr)
        return EXIT_ERROR

    try:
        database.set_timeouts(lock_s=_LOCK_TIMEOUT_S)
        apply_migrations(database)
        # 同時執行的兩個設定會互相覆寫權限目錄而失敗，故排隊
        with database.blocking_lock(_ROLE_LOCK):
            configure_runtime_role(database, role, password)
            if test_database:
                previous = ensure_test_database(database, test_database, role)
                # 改擁有者會改變誰能存取既有內容，須讓管理者看得到
                if previous is not None:
                    print(f"測試資料庫 {test_database} 的擁有者已改為 {role}（原為 {previous}）")
    except psycopg.errors.LockNotAvailable:
        print(
            f"錯誤：等待資料庫鎖超過 {_LOCK_TIMEOUT_S} 秒，未完成設定；"
            "請待其他工作結束（或停止佔用資料庫的連線）後重試",
            file=sys.stderr,
        )
        return EXIT_ERROR
    except Exception as error:
        message = redact_connection_secrets(f"{type(error).__name__}: {error}", password)
        print(f"錯誤：資料庫設定失敗：{message}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        database.close()
    print(f"資料庫已就緒，執行期角色：{role}")
    return EXIT_OK


def _admin_passwords(url: str) -> set[str]:
    passwords = {os.environ.get("PGPASSWORD", "")}
    try:
        passwords.add(str(conninfo_to_dict(url).get("password") or ""))
    except psycopg.ProgrammingError:
        # 網址無法解析時接下來的連線會失敗並回報
        pass
    return passwords - {""}


if __name__ == "__main__":
    sys.exit(main())
