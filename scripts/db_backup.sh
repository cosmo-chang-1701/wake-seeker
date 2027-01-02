#!/usr/bin/env bash
set -euo pipefail

# 資料庫備份腳本（支援 PostgreSQL 與 SQLite 線上一致備份）
# 用法：scripts/db_backup.sh <output_path> [database_url]
# 預設從環境變數 DATABASE_URL 讀取連線位址，不包含任何預設帳密或本機絕對路徑。

if [[ $# -lt 1 || $# -gt 2 ]]; then
    echo "用法：$0 <output_path> [database_url]" >&2
    exit 2
fi

OUTPUT_PATH="$1"
DB_URL="${2:-${DATABASE_URL:-}}"

if [[ -z "${OUTPUT_PATH}" ]]; then
    echo "錯誤：output_path 不可為空" >&2
    exit 2
fi

if [[ -z "${DB_URL}" ]]; then
    echo "錯誤：請以第二個參數或 DATABASE_URL 環境變數提供資料庫連線網址" >&2
    exit 2
fi

OUTPUT_DIR="$(dirname -- "${OUTPUT_PATH}")"
mkdir -p -- "${OUTPUT_DIR}"

if [[ "${DB_URL}" == postgresql://* || "${DB_URL}" == postgres://* ]]; then
    if ! command -v pg_dump >/dev/null 2>&1; then
        echo "錯誤：找不到 pg_dump 指令，請確認已安裝 PostgreSQL 用戶端工具" >&2
        exit 1
    fi
    pg_dump --no-owner --no-acl --file="${OUTPUT_PATH}" "${DB_URL}"
    echo "已完成 PostgreSQL 備份：${OUTPUT_PATH}"
elif [[ "${DB_URL}" == sqlite:///* ]]; then
    SOURCE_DB="${DB_URL#sqlite:///}"
    if [[ -z "${SOURCE_DB}" || ! -f "${SOURCE_DB}" ]]; then
        echo "錯誤：找不到 SQLite 資料庫檔案：${SOURCE_DB}" >&2
        exit 1
    fi
    python3 - "${SOURCE_DB}" "${OUTPUT_PATH}" <<'PY'
import os
import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
tmp_path = f"{dst_path}.tmp"

src = sqlite3.connect(src_path)
dst = sqlite3.connect(tmp_path)
try:
    with dst:
        src.backup(dst)
finally:
    dst.close()
    src.close()

os.replace(tmp_path, dst_path)
PY
    echo "已完成 SQLite 線上備份：${OUTPUT_PATH}"
else
    echo "錯誤：不支援的資料庫網址協定（僅支援 postgresql:// 與 sqlite:///）" >&2
    exit 2
fi
