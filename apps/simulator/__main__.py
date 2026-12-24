import argparse


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="simulator", description="合成資料模擬器")
    # 固定預設種子，讓未指定參數的執行結果也能重現
    parser.add_argument("--seed", type=int, default=42, help="亂數種子（預設 42）")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    print(f"亂數種子：{args.seed}")
    print("模擬器尚未實作（預計於 M1 完成），未產生任何資料。")


if __name__ == "__main__":
    main()
