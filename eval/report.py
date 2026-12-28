"""評估報告的 JSON 結構與文字呈現。"""

from collections.abc import Mapping, Sequence
from typing import Any

from api.pipeline.classifier import Classifier
from eval.config import EvalConfig
from eval.metrics import (
    EVENT_TYPES,
    PlacementRecall,
    Score,
    SeedResult,
    Thresholds,
    find_failures,
    pool_placements,
    pool_results,
)


def build_report(
    results: Sequence[SeedResult], config: EvalConfig, model: Classifier
) -> dict[str, Any]:
    """報告不含時間戳與耗時，相同種子的輸出才能逐位元組一致。"""
    return {
        "synthetic": True,
        "thresholds": {
            "min_precision": config.min_precision,
            "min_recall": config.min_recall,
            "gap_min_iou": config.gap_min_iou,
        },
        "model": {
            "name": model.name,
            "version": model.version,
            "feature_version": model.feature_version,
        },
        "seeds": [_seed_entry(result) for result in results],
        "pooled": {name: _totals(score) for name, score in pool_results(results).items()},
        "dark_target_by_placement": _placement_totals(pool_placements(results)),
        "passed": not _failures(results, config),
    }


def _failures(results: Sequence[SeedResult], config: EvalConfig) -> list[str]:
    return find_failures(results, Thresholds(config.min_precision, config.min_recall))


def _totals(score: Score) -> dict[str, Any]:
    return {
        "tp": score.tp,
        "fp": score.fp,
        "fn": score.fn,
        "precision": score.precision,
        "recall": score.recall,
    }


def _placement_totals(items: Mapping[str, PlacementRecall]) -> dict[str, Any]:
    return {
        name: {"tp": item.tp, "fn": item.fn, "recall": item.recall}
        for name, item in items.items()
    }


def _seed_entry(result: SeedResult) -> dict[str, Any]:
    entry: dict[str, Any] = {"seed": result.seed}
    for name in EVENT_TYPES:
        score = result.scores[name]
        entry[name] = {
            **_totals(score),
            "false_positives": list(score.false_positives),
            "false_negatives": list(score.false_negatives),
        }
    entry["dark_targets_injected"] = result.dark_targets_injected
    entry["dark_targets_found"] = result.dark_targets_found
    entry["correlation_success_rate"] = result.correlation_success_rate
    entry["untraceable_events"] = result.untraceable_events
    entry["dark_target_by_placement"] = _placement_totals(result.dark_target_by_placement)
    return entry


def format_report(
    results: Sequence[SeedResult], config: EvalConfig, model: Classifier
) -> str:
    lines = [
        "事件偵測評估報告（合成資料）",
        f"模型：{model.name} {model.version}（特徵版本 {model.feature_version}）",
        f"門檻：precision ≥ {config.min_precision}、recall ≥ {config.min_recall}、"
        f"ais_gap 與 station_degraded 時間重疊 ≥ {config.gap_min_iou}",
    ]
    for result in results:
        lines += _format_seed(result)
    lines += ["", "[彙總]", *_format_table(pool_results(results))]
    lines += _format_placements(pool_placements(results))
    failures = _failures(results, config)
    lines += ["", "結果：" + ("未通過" if failures else "通過")]
    lines += [f"  {failure}" for failure in failures]
    return "\n".join(lines)


def _format_seed(result: SeedResult) -> list[str]:
    rate = result.correlation_success_rate
    lines = ["", f"[種子 {result.seed}]", *_format_table(result.scores)]
    lines += [
        f"  注入的無 AIS 目標至少偵測到一次：{result.dark_targets_found} / "
        f"{result.dark_targets_injected}（僅供參考）",
        "  關聯成功率：" + ("尚無" if rate is None else f"{rate:.1%}"),
        f"  無法追溯的事件：{result.untraceable_events}",
    ]
    lines += _format_placements(result.dark_target_by_placement)
    for name in EVENT_TYPES:
        score = result.scores[name]
        for label, members in (
            ("誤報", score.false_positives),
            ("漏報", score.false_negatives),
        ):
            if members:
                lines.append(f"  {name} {label}：{'、'.join(members)}")
    return lines


def _format_table(scores: Mapping[str, Score]) -> list[str]:
    lines = [f"  {'type':<18}{'TP':>5}{'FP':>5}{'FN':>5}{'precision':>11}{'recall':>9}"]
    for name in EVENT_TYPES:
        score = scores[name]
        lines.append(
            f"  {name:<18}{score.tp:>5}{score.fp:>5}{score.fn:>5}"
            f"{_ratio_text(score.precision):>11}{_ratio_text(score.recall):>9}"
        )
    return lines


def _format_placements(items: Mapping[str, PlacementRecall]) -> list[str]:
    lines = ["  dark_target 各放置類別的 recall（僅供參考，不影響通過判定）"]
    if not items:
        return [*lines, "  尚無（對帳檔沒有放置類別）"]
    lines.append(f"  {'placement':<18}{'TP':>5}{'FN':>5}{'recall':>9}")
    for name, item in items.items():
        lines.append(f"  {name:<18}{item.tp:>5}{item.fn:>5}{_ratio_text(item.recall):>9}")
    return lines


def _ratio_text(value: float | None) -> str:
    return "null" if value is None else f"{value:.3f}"
