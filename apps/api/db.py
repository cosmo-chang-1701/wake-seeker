"""PostgreSQL 與 SQLite 共用的精簡資料庫層（不使用 ORM）。"""

import os
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ContextManager, Literal

import psycopg
from psycopg.rows import dict_row

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

Dialect = Literal["postgresql", "sqlite"]

_SQLITE_PREFIX = "sqlite:///"
_POSTGRESQL_PREFIX = "postgresql://"


class Database:
    """以 autocommit 搭配明確交易運作，讓兩種方言的交易邊界一致。"""

    dialect: Dialect

    def __init__(self, dialect: Dialect, connection: Any) -> None:
        self.dialect = dialect
        self._connection = connection
        self._depth = 0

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

    def close(self) -> None:
        self._connection.close()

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
            if nested:
                self._connection.execute(f"ROLLBACK TO {savepoint}")
                self._connection.execute(f"RELEASE {savepoint}")
            elif self._connection.in_transaction:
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


def _connect_postgresql(url: str, search_path: str | None) -> Database:
    connection = psycopg.connect(url, autocommit=True, row_factory=dict_row)
    database = Database("postgresql", connection)
    if search_path is not None:
        quoted = '"' + search_path.replace('"', '""') + '"'
        database.fetch_all("SELECT set_config('search_path', ?, false)", (quoted,))
    return database


def _connect_sqlite(path: str) -> Database:
    connection = sqlite3.connect(path, isolation_level=None)
    connection.execute("PRAGMA foreign_keys = ON")
    # 讓 REPLACE 隱含的刪除也會觸發唯讀保護的 trigger
    connection.execute("PRAGMA recursive_triggers = ON")
    return Database("sqlite", connection)


def database_url_from_env() -> str:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        raise RuntimeError("未設定環境變數 DATABASE_URL，無法連線資料庫")
    return url


def apply_migrations(database: Database) -> list[str]:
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
