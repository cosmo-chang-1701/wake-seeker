"""事件比對與 precision / recall 計算：純函式，不存取資料庫或檔案。"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

EVENT_TYPES = ("dark_target", "ais_gap", "implausible_jump", "station_degraded")
# SPEC 驗收重點：dark_target 必須每個種子都達標，不得靠彙總值掩蓋
PER_SEED_TYPES = ("dark_target",)


@dataclass(frozen=True)
class Score:
    tp: int
    fp: int
    fn: int
    false_positives: tuple[str, ...] = ()
    false_negatives: tuple[str, ...] = ()

    @property
    def precision(self) -> float | None:
        return _ratio(self.tp, self.tp + self.fp)

    @property
    def recall(self) -> float | None:
        return _ratio(self.tp, self.tp + self.fn)


@dataclass(frozen=True)
class PlacementRecall:
    """單一放置類別的偵測數；誤報沒有放置類別可歸屬，故刻意不提供 precision。"""

    tp: int
    fn: int

    @property
    def recall(self) -> float | None:
        return _ratio(self.tp, self.tp + self.fn)


@dataclass(frozen=True)
class TimeSpan:
    """一段可配對的時間區間；identity 為 AIS 空窗的 MMSI 或站台中斷的站台代號。"""

    identity: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class SeedResult:
    seed: int
    scores: Mapping[str, Score]
    dark_targets_injected: int
    dark_targets_found: int
    correlation_success_rate: float | None
    untraceable_events: int
    # 僅供參考，不影響通過判定；對帳檔沒有放置類別時為空
    dark_target_by_placement: Mapping[str, PlacementRecall] = field(default_factory=dict)


@dataclass(frozen=True)
class Thresholds:
    min_precision: float
    min_recall: float


def _ratio(numerator: int, denominator: int) -> float | None:
    """分母為 0 代表沒有可評估的對象，不可視為滿分。"""
    return None if denominator == 0 else numerator / denominator


def score_units(detected: Iterable[tuple[str, str]], truth: Mapping[str, str]) -> Score:
    """以單位鍵比對（偵測編號或內容雜湊）。

    detected 為各事件的 (單位鍵, 顯示名稱)，truth 為單位鍵到顯示名稱；
    同一單位的第二個事件計為誤報。
    """
    matched: set[str] = set()
    false_positives: list[str] = []
    for key, label in detected:
        if key in truth and key not in matched:
            matched.add(key)
        else:
            false_positives.append(label)
    missed = [label for key, label in truth.items() if key not in matched]
    return Score(
        len(matched),
        len(false_positives),
        len(missed),
        tuple(sorted(false_positives)),
        tuple(sorted(missed)),
    )


def interval_iou(first: TimeSpan, second: TimeSpan) -> float:
    overlap = min(first.end_ms, second.end_ms) - max(first.start_ms, second.start_ms)
    union = (first.end_ms - first.start_ms) + (second.end_ms - second.start_ms) - max(overlap, 0)
    return max(overlap, 0) / union if union > 0 else 0.0


def score_spans(
    detected: Sequence[TimeSpan], truth: Sequence[TimeSpan], min_iou: float
) -> Score:
    """重疊度高者優先配對，每個注入區間與事件最多使用一次。"""
    pairs = sorted(
        (-iou, truth_index, event_index)
        for truth_index, span in enumerate(truth)
        for event_index, event in enumerate(detected)
        if span.identity == event.identity and (iou := interval_iou(span, event)) >= min_iou
    )
    used_truth: set[int] = set()
    used_events: set[int] = set()
    for _, truth_index, event_index in pairs:
        if truth_index not in used_truth and event_index not in used_events:
            used_truth.add(truth_index)
            used_events.add(event_index)
    false_positives = [e.identity for i, e in enumerate(detected) if i not in used_events]
    missed = [s.identity for i, s in enumerate(truth) if i not in used_truth]
    return Score(
        len(used_truth),
        len(false_positives),
        len(missed),
        tuple(sorted(false_positives)),
        tuple(sorted(missed)),
    )


def count_found_targets(
    targets: Iterable[Collection[str]], detected_ids: Collection[str]
) -> int:
    """至少有一次偵測被提出事件的注入目標數；僅供參考，不影響通過判定。"""
    return sum(1 for ids in targets if any(i in detected_ids for i in ids))


def recall_by_placement(
    targets: Iterable[tuple[str, Collection[str]]], detected_ids: Collection[str]
) -> dict[str, PlacementRecall]:
    """依放置類別計算偵測層級的 TP / FN，單位與 dark_target 的 recall 相同。

    targets 為各注入目標的 (放置類別, 偵測編號)。
    """
    units: dict[str, set[str]] = {}
    for placement, ids in targets:
        units.setdefault(placement, set()).update(ids)
    found = set(detected_ids)
    return {
        placement: PlacementRecall(len(ids & found), len(ids - found))
        for placement, ids in units.items()
    }


def pool_placements(results: Sequence[SeedResult]) -> dict[str, PlacementRecall]:
    # 任一種子沒有放置類別時整段留空，否則分項加總會小於 dark_target 彙總
    if not all(result.dark_target_by_placement for result in results):
        return {}
    totals: dict[str, PlacementRecall] = {}
    for result in results:
        for placement, item in result.dark_target_by_placement.items():
            previous = totals.get(placement, PlacementRecall(0, 0))
            totals[placement] = PlacementRecall(previous.tp + item.tp, previous.fn + item.fn)
    return totals


def pool(scores: Iterable[Score]) -> Score:
    """先加總筆數再取比值，避免小樣本種子被放大。"""
    items = list(scores)
    return Score(sum(s.tp for s in items), sum(s.fp for s in items), sum(s.fn for s in items))


def pool_results(results: Sequence[SeedResult]) -> dict[str, Score]:
    return {name: pool(r.scores[name] for r in results) for name in EVENT_TYPES}


def find_failures(results: Sequence[SeedResult], thresholds: Thresholds) -> list[str]:
    """回傳未通過的原因；空清單代表通過。"""
    if not results:
        return ["沒有任何評估結果"]
    failures: list[str] = []
    for name, score in pool_results(results).items():
        failures += _score_failures(f"彙總 {name}", score, thresholds)
    for result in results:
        for name in PER_SEED_TYPES:
            failures += _score_failures(
                f"種子 {result.seed} {name}", result.scores[name], thresholds
            )
        if result.untraceable_events:
            failures.append(
                f"種子 {result.seed} 有 {result.untraceable_events} 個事件無法追溯到原始訊息"
            )
    return failures


def _score_failures(subject: str, score: Score, thresholds: Thresholds) -> list[str]:
    checks = (
        ("precision", score.precision, thresholds.min_precision),
        ("recall", score.recall, thresholds.min_recall),
    )
    return [
        f"{subject} {metric} "
        + ("無法計算（分母為 0）" if value is None else f"{value:.3f} < {minimum}")
        for metric, value, minimum in checks
        if value is None or value < minimum
    ]
