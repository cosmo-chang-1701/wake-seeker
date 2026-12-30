"""RF 與 AIS 時空關聯：候選篩選、指紋歷史、可檢視的信心值組成。"""

import math
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from api.pipeline.config import CorrelationConfig
from api.pipeline.enrich import AisFix, RfDetection
from api.pipeline.geo import (
    METERS_PER_NAUTICAL_MILE,
    dead_reckon,
    haversine_m,
    initial_bearing_deg,
)

ConfidenceLevel = Literal["high", "medium", "low"]


@dataclass(frozen=True)
class Candidate:
    """某 MMSI 在時間窗與距離門檻內、空間與時間加權分數最高的一筆 AIS。"""

    fix: AisFix
    time_delta_ms: int
    distance_m: float
    # 該船門檻內各筆的最小距離（未必出自 fix）；指紋投票只看距離，不受時間差影響
    nearest_distance_m: float


@dataclass(frozen=True)
class FingerprintHistory:
    """同指紋其他偵測的投票結果（不含自己）。"""

    votes: dict[str, int]

    @property
    def support(self) -> int:
        return sum(self.votes.values())

    def share(self, mmsi: str) -> float:
        return self.votes.get(mmsi, 0) / self.support if self.support else 0.0

    @property
    def top(self) -> tuple[str, float] | None:
        if not self.support:
            return None
        mmsi = min(self.votes, key=lambda m: (-self.votes[m], m))
        return mmsi, self.share(mmsi)

    @property
    def has_unique_top(self) -> bool:
        """同票時 top 只是依 MMSI 排序取一個，不足以指認船隻。"""
        counts = sorted(self.votes.values(), reverse=True)
        return bool(counts) and (len(counts) == 1 or counts[0] > counts[1])


@dataclass(frozen=True)
class Components:
    spatial: float
    temporal: float
    fingerprint: float
    course: float


@dataclass(frozen=True)
class RfCorrelation:
    detection: RfDetection
    gate_m: float
    candidate_count: int
    match: Candidate | None
    components: Components | None
    confidence: float | None
    level: ConfidenceLevel | None
    fingerprint_mmsi: str | None
    fingerprint_support: int
    fingerprint_share: float | None
    # 供特徵向量使用：已關聯時為該船在指紋歷史的占比，否則為最高占比
    fingerprint_similarity: float


def gate_m(detection: RfDetection, config: CorrelationConfig) -> float:
    return config.gate_base_m + config.gate_uncertainty_factor * detection.position_uncertainty_m


def spatial_score(distance_m: float, gate: float) -> float:
    return 1 - (distance_m / gate) ** 2


def temporal_score(time_delta_ms: int, config: CorrelationConfig) -> float:
    return 1 - abs(time_delta_ms) / (config.time_window_s * 1000)


def find_candidates(
    detection: RfDetection,
    fixes: Sequence[AisFix],
    times: Sequence[int],
    config: CorrelationConfig,
) -> list[Candidate]:
    """每個 MMSI 回傳一筆候選；fixes 須依 event_time_ms 遞增，times 為其對應時間。

    是否成為候選只由距離門檻決定。同船多筆時取空間與時間加權分數最高者：
    只看距離會讓略近但時間差大得多的一筆勝出，反而壓低信心值。
    同分時依序取時間差絕對值、距離、raw_id 較小者。
    航向分數不參與挑選（位置推算仍使用各筆的 cog），僅在選定後計分。
    """
    window = config.time_window_s * 1000
    gate = gate_m(detection, config)
    start = bisect_left(times, detection.event_time_ms - window)
    end = bisect_right(times, detection.event_time_ms + window)
    best: dict[str, tuple[tuple[float, int, float, str], Candidate]] = {}
    nearest_m: dict[str, float] = {}
    for fix in fixes[start:end]:
        seconds = (detection.event_time_ms - fix.event_time_ms) / 1000
        travelled = fix.sog * METERS_PER_NAUTICAL_MILE / 3600 * seconds
        lat, lon = dead_reckon(fix.lat, fix.lon, fix.cog, travelled)
        distance = haversine_m(lat, lon, detection.lat, detection.lon)
        if distance > gate:
            continue
        nearest_m[fix.mmsi] = min(distance, nearest_m.get(fix.mmsi, distance))
        delta_ms = fix.event_time_ms - detection.event_time_ms
        spatial = spatial_score(distance, gate)
        temporal = temporal_score(delta_ms, config)
        weighted = config.weight_spatial * spatial + config.weight_temporal * temporal
        rank = (-weighted, abs(delta_ms), distance, fix.raw_id)
        current = best.get(fix.mmsi)
        if current is None or rank < current[0]:
            # nearest_distance_m 要掃完所有定位才確定，先以本筆距離佔位
            best[fix.mmsi] = (rank, Candidate(fix, delta_ms, distance, distance))
    return [
        replace(candidate, nearest_distance_m=nearest_m[mmsi])
        for mmsi, (_, candidate) in best.items()
    ]


def fingerprint_histories(
    detections: Sequence[RfDetection], candidates: dict[str, list[Candidate]]
) -> dict[str, FingerprintHistory]:
    """第一輪只看距離投票；排除自己的票，避免以本次結果佐證本次結果。"""
    ballots = {
        d.raw_id: min(
            candidates[d.raw_id], key=lambda c: (c.nearest_distance_m, c.fix.mmsi)
        ).fix.mmsi
        for d in detections
        if d.fingerprint_id is not None and candidates[d.raw_id]
    }
    totals: dict[str, Counter[str]] = {}
    for detection in detections:
        if detection.raw_id in ballots:
            assert detection.fingerprint_id is not None
            totals.setdefault(detection.fingerprint_id, Counter())[ballots[detection.raw_id]] += 1
    histories: dict[str, FingerprintHistory] = {}
    for detection in detections:
        votes: Counter[str] = Counter()
        if detection.fingerprint_id is not None:
            votes.update(totals.get(detection.fingerprint_id, {}))
            if detection.raw_id in ballots:
                votes[ballots[detection.raw_id]] -= 1
        histories[detection.raw_id] = FingerprintHistory(dict(+votes))
    return histories


def course_score(
    detection: RfDetection,
    previous: RfDetection | None,
    cog: float,
    config: CorrelationConfig,
) -> float:
    """以同指紋兩次偵測的位移方向比對 AIS 航向；位移小於定位誤差時方向不可信。"""
    if previous is None:
        return config.neutral_score
    if detection.event_time_ms - previous.event_time_ms > config.course_lookback_s * 1000:
        return config.neutral_score
    moved = haversine_m(previous.lat, previous.lon, detection.lat, detection.lon)
    if moved < previous.position_uncertainty_m + detection.position_uncertainty_m:
        return config.neutral_score
    bearing = initial_bearing_deg(previous.lat, previous.lon, detection.lat, detection.lon)
    return (1 + math.cos(math.radians(bearing - cog))) / 2


def score(
    detection: RfDetection,
    candidate: Candidate,
    history: FingerprintHistory,
    previous: RfDetection | None,
    config: CorrelationConfig,
) -> Components:
    return Components(
        spatial=spatial_score(candidate.distance_m, gate_m(detection, config)),
        temporal=temporal_score(candidate.time_delta_ms, config),
        fingerprint=history.share(candidate.fix.mmsi) if history.support else config.neutral_score,
        course=course_score(detection, previous, candidate.fix.cog, config),
    )


def weighted_confidence(components: Components, config: CorrelationConfig) -> float:
    total = (
        config.weight_spatial * components.spatial
        + config.weight_temporal * components.temporal
        + config.weight_fingerprint * components.fingerprint
        + config.weight_course * components.course
    )
    # 先四捨五入再分級，避免浮點誤差讓剛好落在門檻上的值掉一級
    return round(total, 6)


def confidence_level(confidence: float, config: CorrelationConfig) -> ConfidenceLevel:
    if confidence >= config.high_threshold:
        return "high"
    return "medium" if confidence >= config.medium_threshold else "low"


def correlate_rf(
    detections: Iterable[RfDetection], fixes: Iterable[AisFix], config: CorrelationConfig
) -> list[RfCorrelation]:
    ordered = sorted(detections, key=lambda d: (d.event_time_ms, d.raw_id))
    ais = sorted(fixes, key=lambda f: (f.event_time_ms, f.raw_id))
    times = [fix.event_time_ms for fix in ais]
    candidates = {d.raw_id: find_candidates(d, ais, times, config) for d in ordered}
    histories = fingerprint_histories(ordered, candidates)
    last: dict[str, RfDetection] = {}
    results: list[RfCorrelation] = []
    for detection in ordered:
        fingerprint = detection.fingerprint_id
        previous = None if fingerprint is None else last.get(fingerprint)
        results.append(
            _decide(
                detection,
                candidates[detection.raw_id],
                histories[detection.raw_id],
                previous,
                config,
            )
        )
        if fingerprint is not None:
            last[fingerprint] = detection
    return results


def _decide(
    detection: RfDetection,
    candidates: list[Candidate],
    history: FingerprintHistory,
    previous: RfDetection | None,
    config: CorrelationConfig,
) -> RfCorrelation:
    # 沒有任何候選時三者皆為 None，須先宣告為可空型別
    confidence: float | None
    match: Candidate | None
    components: Components | None
    scored = []
    for candidate in candidates:
        components = score(detection, candidate, history, previous, config)
        scored.append((weighted_confidence(components, config), candidate, components))
    best = min(scored, key=lambda s: (-s[0], s[1].distance_m, s[1].fix.mmsi), default=None)
    confidence, match, components = best if best else (None, None, None)
    top = history.top
    trusted = (
        top is not None
        and history.has_unique_top
        and history.support >= config.fingerprint_min_support
        and top[1] >= config.fingerprint_min_share
    )
    share = None if top is None else top[1]
    return RfCorrelation(
        detection=detection,
        gate_m=gate_m(detection, config),
        candidate_count=len(candidates),
        match=match,
        components=components,
        confidence=confidence,
        level=None if confidence is None else confidence_level(confidence, config),
        fingerprint_mmsi=top[0] if top is not None and trusted else None,
        fingerprint_support=history.support,
        fingerprint_share=share,
        fingerprint_similarity=history.share(match.fix.mmsi) if match else share or 0.0,
    )
