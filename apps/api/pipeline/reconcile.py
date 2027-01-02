"""對帳：比對品質統計與模擬器的 ground truth。

管線中僅本模組讀取對帳檔，確保品質統計本身不可能受預期答案影響。
"""

import json
from collections import Counter
from pathlib import Path
from typing import Any

from api.db import Database
from api.pipeline.events import EVENT_TYPES, EventType
from api.pipeline.messages import SOURCES
from api.pipeline.quality import METRICS, BatchQuality, SourceQuality, measure_batch

# valid 不在對帳檔內，改由收支平衡檢查
RECONCILED_METRICS = tuple(metric for metric in METRICS if metric != "valid")
# 這兩項的成員就是全部收件，比對筆數即可
_COUNT_ONLY = ("received", "unique")
_SAMPLE_LIMIT = 10
# 以本檔位置推得 repo 根目錄，使結果不受目前工作目錄影響
DEFAULT_GROUND_TRUTH_DIR = Path(__file__).resolve().parents[3] / "data" / "ground_truth"


class GroundTruthError(ValueError):
    """對帳檔本身有問題；呼叫端依此與程式錯誤區分。"""


def build_report(database: Database, batch_id: str, ground_truth_dir: Path) -> dict[str, Any]:
    quality = measure_batch(database, batch_id)
    return {**quality.to_report(), "reconciliation": reconcile(quality, ground_truth_dir)}


def reconcile(quality: BatchQuality, ground_truth_dir: Path) -> dict[str, Any]:
    truth, unreadable = find_ground_truth(ground_truth_dir, quality.content_sha256)
    if truth is None:
        return {
            "status": "no_ground_truth",
            "seed": None,
            "items": [],
            "events": [],
            "unreadable_files": unreadable,
        }
    _validate_truth(truth)
    items = [
        _compare(quality, truth, source, metric)
        for source in SOURCES
        for metric in RECONCILED_METRICS
    ]
    events = [
        _compare_events(quality, truth, event_type)
        for event_type in EVENT_TYPES
        if not _predates_labels(truth, event_type)
    ]
    matched = all(item["matched"] for item in items) and all(
        source.balanced for source in quality.sources.values()
    )
    return {
        "status": "matched" if matched else "mismatched",
        "seed": truth["seed"],
        "items": items,
        "events": events,
        "unreadable_files": [],
    }


def _validate_truth(truth: dict[str, Any]) -> None:
    """比對前一次驗完結構與型別：之後的任何例外都是程式錯誤，不可歸咎於對帳檔。"""
    _require(_is_int(truth.get("seed")), "seed")
    counts = _object(truth.get("counts"), "counts")
    members = _object(truth.get("members"), "members")
    for source in SOURCES:
        source_counts = _object(counts.get(source), f"counts.{source}")
        source_members = _object(members.get(source), f"members.{source}")
        for metric in RECONCILED_METRICS:
            _require(_is_int(source_counts.get(metric)), f"counts.{source}.{metric}")
            if metric in _COUNT_ONLY:
                continue
            field = f"members.{source}.{metric}"
            if metric == "duplicate":
                # 鍵是訊息雜湊，屬檔案內容，欄位名稱只報到上一層
                copies = _object(source_members.get(metric), field)
                _require(all(map(_is_int, copies.values())), field)
            else:
                _strings(source_members.get(metric), field)
    _validate_injections(truth)


def _validate_injections(truth: dict[str, Any]) -> None:
    injections = _object(truth.get("injections"), "injections")
    for event_type in EVENT_TYPES:
        if _predates_labels(truth, event_type):
            continue
        entries = _objects(injections.get(event_type), f"injections.{event_type}")
        if event_type == "dark_target":
            for field, target in entries:
                _strings(target.get("rf_event_ids"), f"{field}.rf_event_ids")
    if "clock_offset" in injections:
        for field, entry in _objects(injections["clock_offset"], "injections.clock_offset"):
            _require(isinstance(entry.get("station_id"), str), f"{field}.station_id")
            _require(_is_int(entry.get("offset_ms")), f"{field}.offset_ms")


def _require(valid: bool, field: str) -> None:
    # 只報欄位名稱：對帳檔的值不得回顯到回應
    if not valid:
        raise GroundTruthError(f"對帳檔結構不符，欄位缺少或型別錯誤：{field}")


def _is_int(value: object) -> bool:
    # bool 是 int 的子類別，須另外排除
    return isinstance(value, int) and not isinstance(value, bool)


def _object(value: object, field: str) -> dict[str, Any]:
    _require(isinstance(value, dict), field)
    assert isinstance(value, dict)
    return value


def _objects(value: object, field: str) -> list[tuple[str, dict[str, Any]]]:
    """回傳各元素與其欄位位置。"""
    _require(isinstance(value, list), field)
    assert isinstance(value, list)
    return [
        (f"{field}[{index}]", _object(entry, f"{field}[{index}]"))
        for index, entry in enumerate(value)
    ]


def _strings(value: object, field: str) -> None:
    _require(isinstance(value, list) and all(isinstance(item, str) for item in value), field)


def _predates_labels(truth: dict[str, Any], event_type: EventType) -> bool:
    """舊版模擬器產生的對帳檔沒有站台標籤，不可因此讓整份品質報告失敗。"""
    return event_type == "station_degraded" and event_type not in truth["injections"]


def _compare_events(
    quality: BatchQuality, truth: dict[str, Any], event_type: EventType
) -> dict[str, Any]:
    """僅並列筆數供檢視，不影響對帳結果；逐筆準確度由評估腳本計算。"""
    injections = truth["injections"][event_type]
    # 每筆暗目標偵測各自成立一個事件，其他類型以一次注入計一個事件；
    # 但內容重疊的批次延續同一次站台中斷時，每個批次可能各有一個事件
    injected = (
        sum(len(target["rf_event_ids"]) for target in injections)
        if event_type == "dark_target"
        else len(injections)
    )
    events = quality.correlation.get("events")
    detected = None if events is None else events[event_type]
    return {
        "injection": event_type,
        "injected": injected,
        "detected": detected,
        "difference": None if detected is None else detected - injected,
    }


def find_ground_truth(
    directory: Path, content_sha256: str
) -> tuple[dict[str, Any] | None, list[str]]:
    """以批次檔雜湊認定對帳檔，不依賴檔名或亂數種子。

    找不到時一併回傳無法解讀的檔名（不含路徑，避免報告外洩本機目錄），
    讓使用者分辨「沒有對帳檔」與「對帳檔壞了」。
    """
    unreadable: list[str] = []
    for path in sorted(directory.glob("*.json")):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            # 目錄內無法解讀的檔案不應妨礙尋找
            unreadable.append(path.name)
            continue
        if isinstance(document, dict) and document.get("raw_sha256") == content_sha256:
            return document, []
    return None, sorted(unreadable)


def _wrong_offsets(
    measured: SourceQuality, truth: dict[str, Any], members: Counter[str]
) -> Counter[str]:
    """回傳套用的偏移量不屬於該站任何注入值的成員。

    期間不另外比對：成員清單本身已限定哪些訊息該被校正。因此同一站有多個注入偏移量時，
    套用到另一期間的值不會被偵測出來。
    舊版或手寫的對帳檔沒有注入偏移量，此時略過檢查。
    """
    if "clock_offset" not in truth["injections"]:
        return Counter()
    injected = {
        (entry["station_id"], entry["offset_ms"])
        for entry in truth["injections"]["clock_offset"]
    }
    wrong: Counter[str] = Counter()
    for content_hash, count in members.items():
        applied = measured.corrections[content_hash]
        if (applied.station_id, applied.offset_ms) not in injected:
            wrong[content_hash] = count
    return wrong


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
        if metric == "time_corrected":
            # 校正量錯誤的成員兩邊都列出：預期的校正未出現，出現的是另一種校正
            wrong = _wrong_offsets(measured, truth, expected_members & measured.members[metric])
            missing += wrong
            unexpected += wrong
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
