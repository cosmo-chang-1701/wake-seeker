"""對帳：比對品質統計與模擬器的 ground truth。

管線中僅本模組讀取對帳檔，確保品質統計本身不可能受預期答案影響。
"""

import json
from collections import Counter
from pathlib import Path
from typing import Any

from api.db import Database
from api.pipeline.messages import SOURCES
from api.pipeline.quality import METRICS, BatchQuality, measure_batch

# valid 不在對帳檔內，改由收支平衡檢查
RECONCILED_METRICS = tuple(metric for metric in METRICS if metric != "valid")
# 這兩項的成員就是全部收件，比對筆數即可
_COUNT_ONLY = ("received", "unique")
_SAMPLE_LIMIT = 10
_PENDING = ("ais_gap", "dark_target", "implausible_jump")
_PENDING_REASON = "事件偵測自 M2 開始，尚無偵測結果可對帳"


def build_report(database: Database, batch_id: str, ground_truth_dir: Path) -> dict[str, Any]:
    quality = measure_batch(database, batch_id)
    return {**quality.to_report(), "reconciliation": reconcile(quality, ground_truth_dir)}


def reconcile(quality: BatchQuality, ground_truth_dir: Path) -> dict[str, Any]:
    truth = _find_ground_truth(ground_truth_dir, quality.content_sha256)
    if truth is None:
        return {"status": "no_ground_truth", "seed": None, "items": [], "pending": []}
    try:
        items = [
            _compare(quality, truth, source, metric)
            for source in SOURCES
            for metric in RECONCILED_METRICS
        ]
        pending = [
            {
                "injection": name,
                "injected": len(truth["injections"][name]),
                "reason": _PENDING_REASON,
            }
            for name in _PENDING
        ]
        seed = truth["seed"]
    except (KeyError, TypeError) as error:
        raise ValueError(f"對帳檔結構不符，缺少或無法解讀欄位：{error}") from error
    matched = all(item["matched"] for item in items) and all(
        source.balanced for source in quality.sources.values()
    )
    return {
        "status": "matched" if matched else "mismatched",
        "seed": seed,
        "items": items,
        "pending": pending,
    }


def _find_ground_truth(directory: Path, content_sha256: str) -> dict[str, Any] | None:
    """以批次檔雜湊認定對帳檔，不依賴檔名或亂數種子。"""
    for path in sorted(directory.glob("*.json")):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # 目錄內無法解讀的檔案不應妨礙尋找；找不到時會回報 no_ground_truth
            continue
        if isinstance(document, dict) and document.get("raw_sha256") == content_sha256:
            return document
    return None


def _compare(
    quality: BatchQuality, truth: dict[str, Any], source: str, metric: str
) -> dict[str, Any]:
    measured = quality.sources[source]
    expected = truth["counts"][source][metric]
    actual = measured.counts[metric]
    missing: Counter[str] = Counter()
    unexpected: Counter[str] = Counter()
    if metric not in _COUNT_ONLY:
        # duplicate 為「雜湊 → 多出份數」，其餘為雜湊清單；Counter 兩者皆適用
        expected_members = Counter(truth["members"][source][metric])
        missing = expected_members - measured.members[metric]
        unexpected = measured.members[metric] - expected_members
    return {
        "source": source,
        "metric": metric,
        "expected": expected,
        "actual": actual,
        "difference": actual - expected,
        "matched": expected == actual and not missing and not unexpected,
        "missing_samples": sorted(missing)[:_SAMPLE_LIMIT],
        "unexpected_samples": sorted(unexpected)[:_SAMPLE_LIMIT],
    }
