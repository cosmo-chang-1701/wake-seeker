#!/usr/bin/env bash
set -euo pipefail

# 資料庫還原腳本（支援 PostgreSQL 與 SQLite 原子備份還原）
# 用法：scripts/db_restore.sh <backup_path> [database_url]
# 預設從環境變數 DATABASE_URL 讀取連線位址，不包含任何預設帳密或本機絕對路徑。

if [[ $# -lt 1 || $# -gt 2 ]]; then
    echo "用法：$0 <backup_path> [database_url]" >&2
    exit 2
fi

BACKUP_PATH="$1"
DB_URL="${2:-${DATABASE_URL:-}}"

if [[ -z "${BACKUP_PATH}" || ! -f "${BACKUP_PATH}" ]]; then
    echo "錯誤：找不到備份檔案：${BACKUP_PATH}" >&2
    exit 1
fi

if [[ -z "${DB_URL}" ]]; then
    echo "錯誤：請以第二個參數或 DATABASE_URL 環境變數提供資料庫連線網址" >&2
    exit 2
fi

if [[ "${DB_URL}" == postgresql://* || "${DB_URL}" == postgres://* ]]; then
    if ! command -v psql >/dev/null 2>&1; then
        echo "錯誤：找不到 psql 指令，請確認已安裝 PostgreSQL 用戶端工具" >&2
        exit 1
    fi
    psql --set ON_ERROR_STOP=1 --single-transaction --file="${BACKUP_PATH}" "${DB_URL}"
    echo "已完成 PostgreSQL 還原：${BACKUP_PATH}"
elif [[ "${DB_URL}" == sqlite:///* ]]; then
    TARGET_DB="${DB_URL#sqlite:///}"
    if [[ -z "${TARGET_DB}" ]]; then
        echo "錯誤：SQLite 目標路徑不可為空" >&2
        exit 2
    fi
    TARGET_DIR="$(dirname -- "${TARGET_DB}")"
    mkdir -p -- "${TARGET_DIR}"
    python3 - "${BACKUP_PATH}" "${TARGET_DB}" <<'PY'
import os
import sqlite3
import sys

backup_path, target_path = sys.argv[1], sys.argv[2]
tmp_path = f"{target_path}.restore.tmp"

src = sqlite3.connect(backup_path)
dst = sqlite3.connect(tmp_path)
try:
    with dst:
        src.backup(dst)
finally:
    dst.close()
    src.close()

os.replace(tmp_path, target_path)
PY
    echo "已完成 SQLite 還原：${BACKUP_PATH} -> ${TARGET_DB}"
else
    echo "錯誤：不支援的資料庫網址協定（僅支援 postgresql:// 與 sqlite:///）" >&2
    exit 2
fi
