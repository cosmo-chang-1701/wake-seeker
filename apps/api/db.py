"""PostgreSQL 與 SQLite 共用的精簡資料庫層（不使用 ORM）。"""

import os
import re
import sqlite3
import threading
import zlib
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ContextManager, Literal

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import Conninfo
from psycopg.rows import dict_row

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

Dialect = Literal["postgresql", "sqlite"]

_SQLITE_PREFIX = "sqlite:///"
_POSTGRESQL_PREFIX = "postgresql://"

_MIGRATION_LOCK = "migrations"
# 等待其他寫入者釋放 SQLite 鎖的秒數；經驗值，沿用 sqlite3 模組的預設
SQLITE_BUSY_TIMEOUT_S = 5.0
# 以下 PostgreSQL 連線參數僅在網址與 PG* 環境設定都未指定時採用
# 建立連線的期限（秒）；經驗值
CONNECT_TIMEOUT_S = 5
# 主機無聲消失時，讓等待中的查詢能結束：閒置 30 秒起每 10 秒探測，連續 3 次無回應即中斷；經驗值
KEEPALIVES_IDLE_S = 30
KEEPALIVES_INTERVAL_S = 10
KEEPALIVES_COUNT = 3
# 已送出的資料超過此毫秒數未獲確認即中斷（僅 Linux 有效）；經驗值
TCP_USER_TIMEOUT_MS = 60_000
# 以空白切出的片段；逐段檢查是否含 @，耗時與訊息長度成正比
_TOKEN = re.compile(r"\S+")
# SQLite 沒有 advisory lock，以行程內共用的鎖代替
_SQLITE_LOCKS: dict[str, threading.Lock] = {}


class Database:
    """以 autocommit 搭配明確交易運作，讓兩種方言的交易邊界一致。"""

    dialect: Dialect

    def __init__(self, dialect: Dialect, connection: Any) -> None:
        self.dialect = dialect
        self._connection = connection
        self._depth = 0
        # advisory lock 在同一 session 內可重複取得，需自行記錄才能擋下重入
        self._held_locks: set[str] = set()

    def execute(self, sql: str, params: Sequence[object] = ()) -> int:
        cursor = self._connection.cursor()
        try:
            self._run(cursor, sql, params)
            return int(cursor.rowcount)
        finally:
            cursor.close()

    def execute_many(self, sql: str, rows: Iterable[Sequence[object]]) -> None:
        cursor = self._connection.cursor()
        try:
            cursor.executemany(self._translate(sql), rows)
        finally:
            cursor.close()

    def execute_script(self, sql: str) -> None:
        """執行不帶參數的多句 SQL（僅供 migration 使用）。"""
        if self.dialect == "postgresql":
            self.execute(sql)
            return
        # sqlite3 的 executescript 會先提交進行中的交易，故自行切句以維持原子性
        for statement in _split_sqlite_script(sql):
            self.execute(statement)

    def fetch_all(self, sql: str, params: Sequence[object] = ()) -> list[dict[str, Any]]:
        cursor = self._connection.cursor()
        try:
            self._run(cursor, sql, params)
            if self.dialect == "postgresql":
                return list(cursor.fetchall())
            names = [column[0] for column in cursor.description]
            return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def transaction(self) -> ContextManager[None]:
        if self.dialect == "postgresql":
            return self._postgresql_transaction()
        return self._sqlite_transaction()

    def snapshot(self) -> ContextManager[None]:
        """唯讀交易：區塊內所有查詢看到同一份資料狀態。"""
        # 併入既有交易會沿用其隔離層級，無法保證一致性，故直接拒絕
        if self._in_transaction():
            raise RuntimeError("已在交易中，無法開啟唯讀快照")
        if self.dialect == "postgresql":
            return self._postgresql_snapshot()
        return self._sqlite_snapshot()

    @contextmanager
    def exclusive(self, name: str) -> Iterator[bool]:
        """不等待的具名互斥鎖，回傳是否取得。"""
        if name in self._held_locks or not self._try_lock(name):
            yield False
            return
        self._held_locks.add(name)
        try:
            with self._releasing(name):
                yield True
        finally:
            self._held_locks.discard(name)

    def encrypt_role_password(self, role: str, password: str) -> str:
        """在用戶端算出角色的 SCRAM 驗證值；伺服器因此不會收到、也不會記錄明文密碼。"""
        if self.dialect != "postgresql":
            raise RuntimeError("僅 PostgreSQL 有資料庫角色")
        verifier: bytes = self._connection.pgconn.encrypt_password(
            password.encode("utf-8"), role.encode("utf-8"), b"scram-sha-256"
        )
        return verifier.decode("ascii")

    def set_timeouts(self, *, statement_s: int | None = None, lock_s: int | None = None) -> None:
        """設定此連線的語句與鎖等待期限；None 表示不變更，0 表示不限時。"""
        # SQLite 沒有對應設定，鎖等待由 SQLITE_BUSY_TIMEOUT_S 控制
        if self.dialect == "sqlite":
            return
        for name, seconds in (("statement_timeout", statement_s), ("lock_timeout", lock_s)):
            if seconds is not None:
                self.fetch_all("SELECT set_config(?, ?, false)", (name, f"{seconds}s"))

    def close(self) -> None:
        self._connection.close()

    def _in_transaction(self) -> bool:
        if self.dialect == "sqlite":
            return bool(self._connection.in_transaction)
        return bool(self._connection.info.transaction_status != psycopg.pq.TransactionStatus.IDLE)

    def _try_lock(self, name: str) -> bool:
        if self.dialect == "sqlite":
            # 跨行程的寫入者已由各階段的 BEGIN IMMEDIATE 序列化
            return _SQLITE_LOCKS.setdefault(name, threading.Lock()).acquire(blocking=False)
        rows = self.fetch_all(
            "SELECT pg_try_advisory_lock(hashtext(current_schema()), ?) AS acquired",
            (_lock_key(name),),
        )
        return bool(rows[0]["acquired"])

    def _unlock(self, name: str) -> None:
        if self.dialect == "sqlite":
            _SQLITE_LOCKS[name].release()
            return
        self.fetch_all(
            "SELECT pg_advisory_unlock(hashtext(current_schema()), ?)", (_lock_key(name),)
        )

    @contextmanager
    def _releasing(self, name: str) -> Iterator[None]:
        """離開區塊時釋放已取得的鎖。"""
        try:
            yield
        except BaseException as error:
            try:
                self._unlock(name)
            except Exception as release_error:
                # 連線中斷時鎖隨 session 結束釋放，不可蓋掉原始錯誤
                error.add_note(f"釋放鎖 {name} 失敗：{release_error}")
            raise
        self._unlock(name)

    @contextmanager
    def blocking_lock(self, name: str) -> Iterator[None]:
        """等待到取得為止；僅 PostgreSQL 需要，SQLite 由寫入交易序列化。"""
        if self.dialect == "sqlite":
            yield
            return
        self.fetch_all(
            "SELECT pg_advisory_lock(hashtext(current_schema()), ?)", (_lock_key(name),)
        )
        with self._releasing(name):
            yield

    def _translate(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.dialect == "postgresql" else sql

    def _run(self, cursor: Any, sql: str, params: Sequence[object]) -> None:
        if self.dialect == "sqlite":
            cursor.execute(sql, tuple(params))
        elif params:
            cursor.execute(self._translate(sql), tuple(params))
        else:
            # 不帶參數時 psycopg 才允許一次執行多句
            cursor.execute(sql)

    @contextmanager
    def _postgresql_transaction(self) -> Iterator[None]:
        with self._connection.transaction():
            yield

    @contextmanager
    def _postgresql_snapshot(self) -> Iterator[None]:
        with self._connection.transaction():
            # 預設的 READ COMMITTED 每句各取快照，重跑中的資料會混在一起
            self.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            yield

    @contextmanager
    def _sqlite_snapshot(self) -> Iterator[None]:
        # 延遲交易不取寫入鎖，其他連線正在寫入時仍可讀取
        self._connection.execute("BEGIN")
        self._depth += 1
        try:
            yield
            self._connection.execute("COMMIT")
        except BaseException:
            if self._connection.in_transaction:
                self._connection.execute("ROLLBACK")
            raise
        finally:
            self._depth -= 1

    @contextmanager
    def _sqlite_transaction(self) -> Iterator[None]:
        # 巢狀呼叫以 savepoint 處理，行為與 psycopg 一致
        savepoint = f"nested_{self._depth}"
        nested = self._depth > 0
        # IMMEDIATE：一開始就取得寫入鎖，避免交易中途升級鎖而失敗
        self._connection.execute(f"SAVEPOINT {savepoint}" if nested else "BEGIN IMMEDIATE")
        self._depth += 1
        try:
            yield
            self._connection.execute(f"RELEASE {savepoint}" if nested else "COMMIT")
        except BaseException:
            # SQLite 遇磁碟已滿、I/O 錯誤或 OR ROLLBACK 時會自行回滾整個交易，savepoint 隨之消失；
            # 此時再回滾只會拋出新錯誤，蓋掉原始原因
            if self._connection.in_transaction:
                if nested:
                    self._connection.execute(f"ROLLBACK TO {savepoint}")
                    self._connection.execute(f"RELEASE {savepoint}")
                else:
                    self._connection.execute("ROLLBACK")
            raise
        finally:
            self._depth -= 1


def connect(url: str, *, search_path: str | None = None) -> Database:
    if url.startswith(_POSTGRESQL_PREFIX):
        return _connect_postgresql(url, search_path)
    if url.startswith(_SQLITE_PREFIX) and len(url) > len(_SQLITE_PREFIX):
        if search_path is not None:
            raise ValueError("search_path 僅適用於 PostgreSQL")
        return _connect_sqlite(url.removeprefix(_SQLITE_PREFIX))
    # 不回退到 SQLite，也不在訊息中回顯網址（可能含密碼）
    raise ValueError(
        "不支援的資料庫網址，請使用 postgresql://...、sqlite:///相對路徑 或 sqlite:////絕對路徑"
    )


def _lock_key(name: str) -> int:
    # 同名在不同行程須得到相同鍵值（內建 hash 每次啟動都不同），且要落在 int4 範圍
    return zlib.crc32(name.encode("utf-8")) & 0x7FFFFFFF


def _connect_postgresql(url: str, search_path: str | None) -> Database:
    connection = psycopg.connect(
        url, autocommit=True, row_factory=dict_row, **_client_defaults(url)
    )
    database = Database("postgresql", connection)
    if search_path is not None:
        quoted = '"' + search_path.replace('"', '""') + '"'
        database.fetch_all("SELECT set_config('search_path', ?, false)", (quoted,))
    return database


def _client_defaults(url: str) -> dict[str, Any]:
    """要補上的連線參數；關鍵字參數會蓋過網址與環境設定，故已指定者一律略過。"""
    defaults = {
        "connect_timeout": CONNECT_TIMEOUT_S,
        "keepalives_idle": KEEPALIVES_IDLE_S,
        "keepalives_interval": KEEPALIVES_INTERVAL_S,
        "keepalives_count": KEEPALIVES_COUNT,
        "tcp_user_timeout": TCP_USER_TIMEOUT_MS,
    }
    parameters = conninfo_to_dict(url)
    # 網址指定的服務檔內容無法由此得知，任何預設值都可能蓋過它，故整組不帶
    if "service" in parameters:
        return {}
    # libpq 的預設值清單已併入 PG* 環境變數與 PGSERVICE 服務檔的內容
    from_environment = {option.keyword.decode() for option in Conninfo.get_defaults() if option.val}
    configured = from_environment | parameters.keys()
    return {name: value for name, value in defaults.items() if name not in configured}


def _connect_sqlite(path: str) -> Database:
    # API 的每個請求各用一條連線，開啟、使用、關閉可能落在不同工作執行緒，
    # 但同一時間只有一個請求使用，故可安全關閉執行緒檢查
    connection = sqlite3.connect(
        path, timeout=SQLITE_BUSY_TIMEOUT_S, isolation_level=None, check_same_thread=False
    )
    connection.execute("PRAGMA foreign_keys = ON")
    # 讓 REPLACE 隱含的刪除也會觸發唯讀保護的 trigger
    connection.execute("PRAGMA recursive_triggers = ON")
    return Database("sqlite", connection)


def is_sqlite_busy(error: BaseException) -> bool:
    """鎖等待逾時可稍後重試，須與其他操作錯誤區分。"""
    if not isinstance(error, sqlite3.OperationalError):
        return False
    code = getattr(error, "sqlite_errorcode", None)
    # 延伸錯誤碼的低位元組才是主要錯誤碼
    return code is not None and code & 0xFF == sqlite3.SQLITE_BUSY


def is_database_busy(error: BaseException) -> bool:
    """鎖等待或語句逾時：出錯的交易沒有提交，可稍後重試。"""
    timeouts = (psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled)
    return is_sqlite_busy(error) or isinstance(error, timeouts)


def redact_connection_secrets(message: str, *extra: str) -> str:
    """遮蔽訊息中的資料庫網址與密碼；驅動程式組出的連線錯誤可能帶出它們。"""
    url = os.environ.get("DATABASE_URL", "")
    secrets = [url, os.environ.get("PGPASSWORD", ""), *extra]
    if url.startswith(_POSTGRESQL_PREFIX):
        try:
            secrets.append(str(conninfo_to_dict(url).get("password") or ""))
        except psycopg.ProgrammingError:
            # 網址無法解析時沒有可取出的密碼，仍由下方規則遮蔽
            pass
    # 由長到短取代：一個密碼是另一個的一部分時，先換掉短的會讓長的殘留片段
    for secret in sorted(secrets, key=len, reverse=True):
        if secret:
            message = message.replace(secret, "***")
    # 密碼中未跳脫的 @ 會使其後半段被當成主機名稱，故含 @ 的片段整段遮蔽
    return _TOKEN.sub(lambda match: "***" if "@" in match[0] else match[0], message)


def database_url_from_env() -> str:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        raise RuntimeError("未設定環境變數 DATABASE_URL，無法連線資料庫")
    return url


def apply_migrations(database: Database) -> list[str]:
    # API 啟動與 CLI 可能同時執行；連建立版本表也可能相撞，故整段上鎖
    with database.blocking_lock(_MIGRATION_LOCK):
        try:
            # 結構已是最新時不可下任何 DDL：PostgreSQL 即使資料表已存在，
            # CREATE TABLE IF NOT EXISTS 仍先檢查 schema 的 CREATE 權限，執行期的受限角色沒有
            if not _has_pending_migrations(database):
                return []
            return _apply_pending_migrations(database)
        except psycopg.errors.InsufficientPrivilege as error:
            raise RuntimeError(
                "資料庫結構不是最新版本，且目前帳號無權更新；請以管理帳號執行 python -m api.db_setup"
            ) from error


def _has_pending_migrations(database: Database) -> bool:
    if database.dialect == "postgresql":
        table_exists = "SELECT to_regclass('schema_migrations') IS NOT NULL AS present"
    else:
        table_exists = (
            "SELECT COUNT(*) AS present FROM sqlite_master"
            " WHERE type = 'table' AND name = 'schema_migrations'"
        )
    if not database.fetch_all(table_exists)[0]["present"]:
        return True
    rows = database.fetch_all("SELECT version FROM schema_migrations")
    applied = {row["version"] for row in rows}
    return any(version not in applied for version, _ in _migration_files(database.dialect))


def _apply_pending_migrations(database: Database) -> list[str]:
    database.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version TEXT NOT NULL PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied: list[str] = []
    for version, path in _migration_files(database.dialect):
        # 結構變更與版本紀錄同一交易，避免中斷後留下半套結構
        with database.transaction():
            if database.fetch_all(
                "SELECT version FROM schema_migrations WHERE version = ?", (version,)
            ):
                continue
            database.execute_script(path.read_text(encoding="utf-8"))
            now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            database.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, now),
            )
            applied.append(version)
    return applied


def _migration_files(dialect: Dialect) -> list[tuple[str, Path]]:
    files: list[tuple[str, Path]] = []
    for path in MIGRATIONS_DIR.glob("*.sql"):
        version, _, variant = path.name.removesuffix(".sql").partition(".")
        if variant in ("", dialect):
            files.append((version, path))
    return sorted(files)


def _split_sqlite_script(sql: str) -> Iterator[str]:
    buffer = ""
    for piece in sql.split(";"):
        buffer += piece + ";"
        # trigger 本體含分號，需由 SQLite 判斷語句是否完整
        if sqlite3.complete_statement(buffer):
            if buffer.strip() != ";":
                yield buffer
            buffer = ""
