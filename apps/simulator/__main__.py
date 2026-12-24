import argparse
from pathlib import Path

from simulator.output import write_batch

# 以本檔位置推得 repo 根目錄，使結果不受目前工作目錄影響
REPO_ROOT = Path(__file__).resolve().parents[2]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="simulator", description="合成資料模擬器")
    # 固定預設種子，讓未指定參數的執行結果也能重現
    parser.add_argument("--seed", type=int, default=42, help="亂數種子（預設 42）")
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=REPO_ROOT / "data" / "raw",
        help="原始批次輸出目錄",
    )
    parser.add_argument(
        "--ground-truth-dir",
        type=Path,
        default=REPO_ROOT / "data" / "ground_truth",
        help="對帳檔輸出目錄",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    result = write_batch(args.seed, args.raw_dir, args.ground_truth_dir)
    counts = result.counts
    print(f"已產生合成資料（非真實資料），亂數種子：{args.seed}")
    print(f"原始批次：{result.raw_path}")
    print(f"對帳檔：{result.ground_truth_path}")
    print(
        f"接收 {counts['received']} 筆、不重複 {counts['unique']} 筆、"
        f"重複 {counts['duplicate']} 筆、補傳 {counts['late_arrival']} 筆、"
        f"缺值 {counts['missing_value']} 筆、應隔離 {counts['quarantined']} 筆、"
        f"時間校正 {counts['time_corrected']} 筆、格式正規化 {counts['format_normalized']} 筆"
    )


if __name__ == "__main__":
    main()
