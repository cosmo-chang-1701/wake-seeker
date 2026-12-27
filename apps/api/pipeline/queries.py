"""各階段共用的小型查詢。"""

from collections.abc import Sequence
from itertools import pairwise

from api.db import Database


class StagePrerequisiteError(RuntimeError):
    """前置階段尚未完成或已過期；呼叫端依此與非預期錯誤區分。"""


def count_rows(database: Database, sql: str, batch_id: str) -> int:
    """sql 需為單一參數（batch_id）且結果欄位名為 total 的計數查詢。"""
    return int(database.fetch_all(sql, (batch_id,))[0]["total"])


def require_landed_batch(database: Database, batch_id: str) -> None:
    """未落地的批次若照常執行，會留下筆數為 0 的假成功紀錄。"""
    sql = "SELECT COUNT(*) AS total FROM ingest_batches WHERE batch_id = ?"
    if count_rows(database, sql, batch_id) == 0:
        raise LookupError(f"批次 {batch_id} 尚未落地")


def in_batch_content(column: str) -> str:
    """回傳判斷 column（原始訊息 id）是否為本批次內容列的 SQL 條件，含一個 batch_id 參數。

    跨批次重複的內容只由最早的批次持有，若僅看 batch_id，後到批次的計算會缺少脈絡。
    column 僅能是程式內的欄位名稱，不可帶入外部輸入。
    """
    return (
        f"{column} IN (SELECT d.raw_id FROM raw_messages r JOIN deduped_messages d"
        " ON d.source = r.source AND d.content_hash = r.content_hash"
        " WHERE r.batch_id = ?)"
    )


def require_stages_current(database: Database, batch_id: str, stages: Sequence[str]) -> None:
    """階段未成功或下游尚未跟上時，資料表內容不代表一次完整處理的結果。

    stages 須依管線順序排列。
    """
    rows = database.fetch_all(
        "SELECT stage, run_seq, status FROM pipeline_runs WHERE batch_id = ? ORDER BY run_seq",
        (batch_id,),
    )
    latest = {row["stage"]: row for row in rows}
    for stage in stages:
        if stage not in latest:
            raise StagePrerequisiteError(f"批次 {batch_id} 尚未執行 {stage} 階段，無法產生品質報告")
        if latest[stage]["status"] != "success":
            raise StagePrerequisiteError(
                f"批次 {batch_id} 最近一次 {stage} 階段失敗，請重跑成功後再產生品質報告"
            )
    # landing 只增不改，重跑不會使下游結果過期
    for earlier, later in pairwise(stage for stage in stages if stage != "landing"):
        if latest[earlier]["run_seq"] > latest[later]["run_seq"]:
            raise StagePrerequisiteError(
                f"批次 {batch_id} 在最近一次 {later} 之後重跑過 {earlier}，請先重跑 {later}"
            )
