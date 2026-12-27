"""示範資料一次性載入：僅在空資料庫放入一批合成資料，其餘情況不動資料庫。

放在 api.pipeline 之外：該套件不得匯入模擬器，也不得接觸對帳檔。

結束代碼：0 已載入、無需載入或停用；2 設定或處理錯誤。
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

from api.db import Database, apply_migrations, connect, database_url_from_env
from api.pipeline.__main__ import DEFAULT_RAW_DIR
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import read_batch_file
from api.pipeline.reconcile import DEFAULT_GROUND_TRUTH_DIR
from api.pipeline.runner import PipelineBusyError, run_pipeline
from simulator.output import write_batch

EXIT_OK = 0
EXIT_ERROR = 2

_DATA_EXISTS = "資料庫已有資料，不載入示範用合成資料"


def load_demo(database: Database, seed: int, raw_dir: Path, ground_truth_dir: Path) -> None:
    """資料庫須已套用 migration。"""
    raw_name = f"seed-{seed}.jsonl"
    truth_name = f"seed-{seed}.json"
    batches = _batches(database)
    stored_id: str | None = None
    served = False
    if batches:
        if len(batches) != 1 or batches[0]["source_name"] != raw_name:
            print(_DATA_EXISTS)
            return
        stored_id = batches[0]["batch_id"]
        served = _has_served(database, stored_id)
        # 已完整載入且對帳檔仍在時，不必花時間重新產生
        if served and os.path.isfile(ground_truth_dir / truth_name):
            print(_DATA_EXISTS)
            return

    with tempfile.TemporaryDirectory() as temporary:
        generated = Path(temporary)
        write_batch(seed, generated / "raw", generated / "ground_truth")
        batch = read_batch_file(generated / "raw" / raw_name)
        # 檔名相同不代表內容相同（例如模擬器改版後），須以內容雜湊確認
        if stored_id is not None and batch.batch_id != stored_id:
            print(_DATA_EXISTS)
            return
        _save_files(
            [
                (generated / "ground_truth" / truth_name, ground_truth_dir / truth_name),
                (generated / "raw" / raw_name, raw_dir / raw_name),
            ]
        )

    if served:
        print(f"合成資料批次 {batch.batch_id} 已載入過，僅嘗試補回檔案")
        return
    # 產生資料需要時間，期間可能已有其他來源匯入
    if any(row["batch_id"] != batch.batch_id for row in _batches(database)):
        print(_DATA_EXISTS)
        return
    run_pipeline(database, batch, load_pipeline_config())
    print(f"已載入合成資料批次 {batch.batch_id}（亂數種子 {seed}）")


def _batches(database: Database) -> list[dict[str, str]]:
    return database.fetch_all("SELECT batch_id, source_name FROM ingest_batches")


def _has_served(database: Database, batch_id: str) -> bool:
    """serve 為最後階段，沒有成功紀錄代表前次載入可能中斷。"""
    rows = database.fetch_all(
        "SELECT COUNT(*) AS total FROM pipeline_runs"
        " WHERE batch_id = ? AND stage = 'serve' AND status = 'success'",
        (batch_id,),
    )
    return int(rows[0]["total"]) > 0


def _save_files(copies: list[tuple[Path, Path]]) -> None:
    """掛載目錄的擁有者可能與容器使用者不同；寫不進去不應讓工作台空白。"""
    try:
        for source, target in copies:
            target.parent.mkdir(parents=True, exist_ok=True)
            # 先寫暫名再改名：中斷時不會留下看似存在的半個檔案，下次才能補回
            partial = target.with_name(f"{target.name}.part")
            shutil.copyfile(source, partial)
            partial.replace(target)
    except OSError as error:
        print(
            f"警告：無法寫入合成資料檔案（{type(error).__name__}），對帳與評估將無法使用；"
            "請將 APP_UID／APP_GID 設為本機使用者的 UID／GID"
        )


def main(
    raw_dir: Path = DEFAULT_RAW_DIR, ground_truth_dir: Path = DEFAULT_GROUND_TRUTH_DIR
) -> int:
    value = os.environ.get("DEMO_SEED", "")
    if not value:
        print("未設定 DEMO_SEED，停用示範用合成資料載入")
        return EXIT_OK
    try:
        seed = int(value)
    except ValueError:
        print("錯誤：DEMO_SEED 必須是整數（合成資料的亂數種子）", file=sys.stderr)
        return EXIT_ERROR

    try:
        database = connect(database_url_from_env())
    except Exception as error:
        # 驅動程式的訊息可能回顯連線字串（含密碼），故只印例外類型
        print(
            f"錯誤：無法連線資料庫，未載入合成資料（{type(error).__name__}）", file=sys.stderr
        )
        return EXIT_ERROR

    try:
        apply_migrations(database)
        load_demo(database, seed, raw_dir, ground_truth_dir)
    except PipelineBusyError:
        print("另一個管線正在執行中，本次不載入示範用合成資料")
    except Exception as error:
        print(f"錯誤：載入合成資料失敗：{type(error).__name__}: {error}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        database.close()
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
