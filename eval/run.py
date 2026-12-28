"""合成資料的事件偵測評估。

結束代碼：0 通過、1 未達門檻、2 錯誤。
"""

import argparse
import json
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from api.db import apply_migrations, connect
from api.pipeline.classifier import RuleBaselineClassifier
from api.pipeline.config import PipelineConfig, load_pipeline_config
from api.pipeline.messages import read_batch_file
from api.pipeline.runner import run_pipeline
from eval.config import EvalConfig, load_eval_config
from eval.metrics import EVENT_TYPES, SeedResult
from eval.report import build_report, format_report
from eval.results import collect_result
from simulator.output import write_batch

EXIT_PASSED = 0
EXIT_FAILED = 1
EXIT_ERROR = 2


def evaluate_seed(
    seed: int, pipeline_config: PipelineConfig, gap_min_iou: float
) -> SeedResult:
    """全程使用臨時目錄與 SQLite，不碰 DATABASE_URL 與 repo 的 data/。"""
    with tempfile.TemporaryDirectory(prefix="eval-") as directory:
        root = Path(directory)
        written = write_batch(seed, root / "raw", root / "ground_truth")
        database = connect(f"sqlite:///{root / 'eval.db'}")
        try:
            apply_migrations(database)
            batch = read_batch_file(written.raw_path)
            run_pipeline(database, batch, pipeline_config)
            # 管線完成後才讀答案，評分資料不可能影響偵測結果
            ground_truth = json.loads(written.ground_truth_path.read_text(encoding="utf-8"))
            result = collect_result(database, batch.batch_id, seed, ground_truth, gap_min_iou)
            # 對帳檔由本次模擬器產生，缺標籤代表程式有誤，不可比照舊檔略過評分
            missing = [name for name in EVENT_TYPES if name not in result.scores]
            if missing:
                raise ValueError(f"對帳檔缺少注入標籤：{'、'.join(missing)}")
            return result
        finally:
            database.close()


def main(
    argv: Sequence[str] | None = None,
    *,
    pipeline_config: PipelineConfig | None = None,
    eval_config: EvalConfig | None = None,
) -> int:
    args = _build_parser().parse_args(argv)
    try:
        return _run(
            args,
            pipeline_config or load_pipeline_config(),
            eval_config or load_eval_config(),
        )
    except Exception as error:
        # 未攔截的例外會以代碼 1 結束，與「未達門檻」混淆
        print(f"錯誤：{type(error).__name__}: {error}", file=sys.stderr)
        return EXIT_ERROR


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m eval.run", description="以合成資料評估事件偵測的 precision 與 recall"
    )
    parser.add_argument("--seeds", type=int, nargs="+", help="覆寫設定檔的亂數種子")
    parser.add_argument("--json", action="store_true", help="標準輸出僅印出 JSON 報告")
    parser.add_argument("--output", type=Path, help="另將 JSON 報告寫入此檔案")
    return parser


def _run(args: argparse.Namespace, pipeline_config: PipelineConfig, config: EvalConfig) -> int:
    seeds = _select_seeds(args.seeds, config)
    results = [evaluate_seed(seed, pipeline_config, config.gap_min_iou) for seed in seeds]
    model = RuleBaselineClassifier(pipeline_config.classifier)
    report = build_report(results, config, model)
    document = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    # 先寫檔：寫入失敗時標準輸出不會留下看似完整的報告
    if args.output is not None:
        args.output.write_text(document, encoding="utf-8")
    if args.json:
        sys.stdout.write(document)
    else:
        print(format_report(results, config, model))
    return EXIT_PASSED if report["passed"] else EXIT_FAILED


def _select_seeds(requested: list[int] | None, config: EvalConfig) -> tuple[int, ...]:
    seeds = config.seeds if requested is None else tuple(requested)
    # 重複的種子會讓同一批資料在彙總值中重複計分
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("亂數種子不可為空或重複")
    return seeds


if __name__ == "__main__":
    sys.exit(main())
