"""各階段共用的小型查詢。"""

from api.db import Database


def count_rows(database: Database, sql: str, batch_id: str) -> int:
    """sql 需為單一參數（batch_id）且結果欄位名為 total 的計數查詢。"""
    return int(database.fetch_all(sql, (batch_id,))[0]["total"])


def require_landed_batch(database: Database, batch_id: str) -> None:
    """未落地的批次若照常執行，會留下筆數為 0 的假成功紀錄。"""
    sql = "SELECT COUNT(*) AS total FROM ingest_batches WHERE batch_id = ?"
    if count_rows(database, sql, batch_id) == 0:
        raise LookupError(f"批次 {batch_id} 尚未落地")
