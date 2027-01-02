"""資料管線命令列介面。

結束代碼：0 對帳一致、1 對帳不一致、2 使用或處理錯誤、3 找不到對應的對帳檔。
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from api.db import Database, apply_migrations, connect, database_url_from_env
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import SOURCES, RawBatch, read_batch_file
from api.pipeline.quality import METRICS
from api.pipeline.reconcile import DEFAULT_GROUND_TRUTH_DIR, RECONCILED_METRICS, build_report
from api.pipeline.runner import PipelineRunResult, run_landing, run_pipeline, run_single_stage

# 以本檔位置推得 repo 根目錄，使結果不受目前工作目錄影響
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RAW_DIR = REPO_ROOT / "data" / "raw"
# 與模擬器的預設種子一致
DEFAULT_SEED = 42
# 依管線順序排列：重跑某階段後，其後各階段的結果即過期
_RERUNNABLE_STAGES = ("normalize", "dedupe_validate", "enrich_correlate", "serve")

EXIT_OK = 0
EXIT_ERROR = 2
_STATUS_EXIT_CODES = {"matched": EXIT_OK, "mismatched": 1, "no_ground_truth": 3}
_STATUS_LABELS = {
    "matched": "一致",
    "mismatched": "不一致",
    "no_ground_truth": "找不到對應的對帳檔，未對帳",
}
_METRIC_LABELS = {
    "received": "接收",
    "unique": "不重複",
    "duplicate": "重複",
    "late_arrival": "補傳",
    "missing_value": "缺值",
    "quarantined": "隔離",
    "time_corrected": "時間校正",
    "format_normalized": "格式正規化",
    "valid": "有效",
}


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        # argparse 的屬性沒有型別資訊，在此標明各子命令回傳結束代碼
        exit_code: int = args.handler(args)
        return exit_code
    except Exception as error:
        # 未攔截的例外會以代碼 1 結束，與「對帳不一致」混淆
        print(f"錯誤：{error}", file=sys.stderr)
        return EXIT_ERROR


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m api.pipeline", description="資料管線與品質報告"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="執行完整管線並輸出品質報告")
    _add_batch_source(run)
    _add_report_options(run)
    run.set_defaults(handler=_run_command)

    stage = commands.add_parser("stage", help="單獨執行一個階段")
    stages = stage.add_subparsers(dest="stage", required=True)
    landing = stages.add_parser("landing", help="將批次檔原文落地")
    _add_batch_source(landing)
    landing.set_defaults(handler=_landing_command)
    for name in _RERUNNABLE_STAGES:
        single = stages.add_parser(name, help=f"重跑 {name} 階段")
        single.add_argument("--batch-id", required=True)
        single.set_defaults(handler=_stage_command)

    report = commands.add_parser("report", help="輸出既有批次的品質報告")
    report.add_argument("--batch-id", required=True)
    _add_report_options(report)
    report.set_defaults(handler=_report_command)
    return parser


def _add_batch_source(parser: argparse.ArgumentParser) -> None:
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--seed", type=int, default=None, help=f"批次的亂數種子（預設 {DEFAULT_SEED}）"
    )
    source.add_argument("--file", type=Path, help="直接指定批次檔")
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR, help="原始批次目錄")


def _add_report_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--ground-truth-dir",
        type=Path,
        default=DEFAULT_GROUND_TRUTH_DIR,
        help="對帳檔目錄",
    )
    parser.add_argument("--json", action="store_true", help="標準輸出僅印出 JSON 報告")


def _load_batch(args: argparse.Namespace) -> RawBatch:
    seed = DEFAULT_SEED if args.seed is None else args.seed
    path: Path = args.file or args.raw_dir / f"seed-{seed}.jsonl"
    if not path.is_file():
        command = f"python -m simulator --seed {seed}"
        if args.raw_dir != DEFAULT_RAW_DIR:
            command += f" --raw-dir {args.raw_dir}"
        raise FileNotFoundError(f"找不到批次檔 {path}，請先產生合成資料：{command}")
    return read_batch_file(path)


def _open_database() -> Database:
    database = connect(database_url_from_env())
    try:
        apply_migrations(database)
    except BaseException:
        database.close()
        raise
    return database


def _run_command(args: argparse.Namespace) -> int:
    batch = _load_batch(args)
    database = _open_database()
    try:
        result = run_pipeline(database, batch, load_pipeline_config())
        # --json 時標準輸出只能有報告，階段資訊改走標準錯誤
        _print_stages(result, sys.stderr if args.json else sys.stdout)
        report = build_report(database, batch.batch_id, args.ground_truth_dir)
    finally:
        database.close()
    return _emit(report, args.json)


def _report_command(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        report = build_report(database, args.batch_id, args.ground_truth_dir)
    finally:
        database.close()
    return _emit(report, args.json)


def _landing_command(args: argparse.Namespace) -> int:
    batch = _load_batch(args)
    database = _open_database()
    try:
        _print_stages(run_landing(database, batch), sys.stdout)
    finally:
        database.close()
    return EXIT_OK


def _stage_command(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        result = run_single_stage(database, args.stage, args.batch_id, load_pipeline_config())
    finally:
        database.close()
    _print_stages(result, sys.stdout)
    later = _RERUNNABLE_STAGES[_RERUNNABLE_STAGES.index(args.stage) + 1 :]
    if later:
        commands = "、".join(
            f"python -m api.pipeline stage {name} --batch-id {args.batch_id}" for name in later
        )
        print(f"提醒：{args.stage} 已更新，請接著依序重跑 {commands}")
    return EXIT_OK


def _print_stages(result: PipelineRunResult, stream: Any) -> None:
    print(f"批次 {result.batch_id}", file=stream)
    for stage in result.stages:
        counts = stage.counts
        print(
            f"  {stage.stage}：輸入 {counts.input_count}、輸出 {counts.output_count}、"
            f"新增 {counts.new_count}、耗時 {stage.duration_ms} ms",
            file=stream,
        )


def _emit(report: dict[str, Any], as_json: bool) -> int:
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("\n".join(_format_report(report)))
    return _STATUS_EXIT_CODES[report["reconciliation"]["status"]]


def _format_report(report: dict[str, Any]) -> list[str]:
    reconciliation = report["reconciliation"]
    items = {(item["source"], item["metric"]): item for item in reconciliation["items"]}
    raw_mode = report.get("data_mode")
    # 兼容僅提供 synthetic 或僅提供 data_mode 的報告結構
    is_synthetic = raw_mode != "live" and bool(report.get("synthetic", True))
    data_mode = (
        raw_mode
        if isinstance(raw_mode, str) and raw_mode
        else ("synthetic" if is_synthetic else "live")
    )
    title = "資料品質報告（合成資料）" if is_synthetic else "資料品質報告（真實模式・無對帳）"
    lines = [
        "",
        title,
        f"批次：{report['batch_id']}",
        f"內容雜湊：{report['content_sha256']}",
    ]
    if not is_synthetic:
        rf_text = "可用" if report.get("rf_available", True) else "不可用"
        unavailable = list(report.get("unavailable_event_types") or ())
        unavailable_text = "、".join(unavailable) if unavailable else "無"
        lines += [
            f"資料模式：{data_mode}",
            f"RF 資料來源：{rf_text}",
            f"不可用事件型別：{unavailable_text}",
            (
                f"時效統計：stale {report.get('stale_count', 0)}、"
                f"expired {report.get('expired_count', 0)}"
            ),
        ]
    for source in SOURCES:
        entry = report["sources"][source]
        lines += ["", f"[{source}]"]
        for metric in METRICS:
            label = f"{_METRIC_LABELS[metric]} ({metric})"
            item = items.get((source, metric))
            if item is None:
                lines.append(f"  {label}：實際 {entry[metric]}")
            else:
                mark = "" if item["matched"] else "  << 不一致"
                lines.append(
                    f"  {label}：預期 {item['expected']}、實際 {item['actual']}、"
                    f"差異 {item['difference']:+d}{mark}"
                )
        lines.append(f"  收支平衡：{_balance_text(entry)}")
    total = report["total"]
    lines += ["", "[合計]"]
    lines += [f"  {_METRIC_LABELS[m]} ({m})：實際 {total[m]}" for m in METRICS]
    lines.append(f"  收支平衡：{_balance_text(total)}")
    lines += _format_correlation(report["correlation"])
    lines += _format_events(reconciliation["events"])
    seed = reconciliation["seed"]
    suffix = "" if seed is None else f"（亂數種子 {seed}）"
    lines += ["", f"對帳結果：{_STATUS_LABELS[reconciliation['status']]}{suffix}"]
    if reconciliation["unreadable_files"]:
        lines.append(f"  無法讀取或解析的對帳檔：{'、'.join(reconciliation['unreadable_files'])}")
    return lines + _format_mismatches(report)


def _format_correlation(correlation: dict[str, Any]) -> list[str]:
    if correlation["status"] != "available":
        return ["", f"關聯成功率：尚無（{correlation['reason']}）"]
    rate = correlation["success_rate"]
    levels = correlation["levels"]
    rate_text = "無可評估的偵測" if rate is None else f"{rate:.1%}"
    return [
        "",
        f"關聯成功率：{rate_text}（已關聯 {correlation['matched']} / 評估 "
        f"{correlation['evaluated']}，未關聯 {correlation['unmatched']}）",
        f"  信心等級：高 {levels['high']}、中 {levels['medium']}、低 {levels['low']}",
        "  候選事件："
        + "、".join(f"{name} {total}" for name, total in correlation["events"].items()),
    ]


def _format_events(events: list[dict[str, Any]]) -> list[str]:
    lines = ["", "事件筆數對照（準確度請以 python -m eval.run 評估）"]
    for entry in events:
        detected = (
            "偵測 尚無"
            if entry["detected"] is None
            else f"偵測 {entry['detected']}、差異 {entry['difference']:+d}"
        )
        lines.append(f"  {entry['injection']}：注入 {entry['injected']}、{detected}")
    if not events:
        lines.append("  無對帳檔，未對照")
    return lines


def _balance_text(entry: dict[str, Any]) -> str:
    verdict = "平衡" if entry["balanced"] else "不平衡"
    return (
        f"{verdict}（接收 {entry['received']}；重複 {entry['duplicate']} + "
        f"有效 {entry['valid']} + 隔離 {entry['quarantined']}）"
    )


def _format_mismatches(report: dict[str, Any]) -> list[str]:
    lines = [
        f"  {source} 收支不平衡：{_balance_text(entry)}"
        for source, entry in report["sources"].items()
        if not entry["balanced"]
    ]
    for item in report["reconciliation"]["items"]:
        metric = item["metric"]
        if item["matched"] or metric not in RECONCILED_METRICS:
            continue
        lines.append(
            f"  {item['source']} {_METRIC_LABELS[metric]} ({metric})：預期 {item['expected']}、"
            f"實際 {item['actual']}、差異 {item['difference']:+d}"
        )
        for key, label in (("missing_samples", "缺少"), ("unexpected_samples", "多出")):
            lines += [f"    {label}：{digest}" for digest in item[key]]
    return ["不一致項目：", *lines] if lines else []


if __name__ == "__main__":
    sys.exit(main())
