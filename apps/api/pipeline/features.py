"""RF 偵測的特徵向量：訊號強度統計、出現頻率、移動模式、指紋相似度。"""

import statistics
from collections.abc import Sequence
from itertools import pairwise

from api.pipeline.correlate import RfCorrelation
from api.pipeline.enrich import RfDetection, speed_kn
from api.pipeline.geo import haversine_m

# 欄位或算法改變時必須更新版本，推論紀錄才能對應到正確的輸入定義
FEATURE_VERSION = "rf-features-1"
_DECIMALS = 6
_MS_PER_HOUR = 3_600_000

FeatureVector = dict[str, float | int]


def emitter_groups(detections: Sequence[RfDetection]) -> dict[str, list[RfDetection]]:
    """回傳各偵測 raw_id 所屬的發射源群組（依時間排序）；無指紋者自成一組。"""
    by_fingerprint: dict[str, list[RfDetection]] = {}
    groups: dict[str, list[RfDetection]] = {}
    for detection in sorted(detections, key=lambda d: (d.event_time_ms, d.raw_id)):
        fingerprint = detection.fingerprint_id
        group = [] if fingerprint is None else by_fingerprint.setdefault(fingerprint, [])
        group.append(detection)
        groups[detection.raw_id] = group
    return groups


def group_features(group: Sequence[RfDetection]) -> FeatureVector:
    """group 須依時間排序。"""
    signals = [d.signal_strength_dbm for d in group]
    span_ms = group[-1].event_time_ms - group[0].event_time_ms
    path_m = sum(haversine_m(a.lat, a.lon, b.lat, b.lon) for a, b in pairwise(group))
    return {
        "signal_mean_dbm": statistics.fmean(signals),
        "signal_std_db": statistics.pstdev(signals),
        "detection_count": len(group),
        # 時間跨度不足一小時以一小時計，避免密集的少量偵測被放大成極高頻率
        "detections_per_hour": len(group) / max(span_ms / _MS_PER_HOUR, 1),
        "mean_speed_kn": speed_kn(path_m, span_ms) or 0.0,
    }


def feature_vector(correlation: RfCorrelation, group: FeatureVector) -> FeatureVector:
    detection = correlation.detection
    vector: FeatureVector = {
        **group,
        "signal_strength_dbm": detection.signal_strength_dbm,
        "fingerprint_similarity": correlation.fingerprint_similarity,
        "has_fingerprint": int(detection.fingerprint_id is not None),
        "ais_matched": int(correlation.match is not None),
        "correlation_confidence": correlation.confidence or 0.0,
    }
    return {
        key: round(value, _DECIMALS) if isinstance(value, float) else value
        for key, value in vector.items()
    }


def build_vectors(
    correlations: Sequence[RfCorrelation], batch_id: str
) -> dict[str, FeatureVector]:
    """correlations 涵蓋全部內容列供群組統計；只回傳本批次持有者的向量。"""
    groups = emitter_groups([c.detection for c in correlations])
    # 同一群組只算一次，避免大群組造成平方時間
    cache: dict[int, FeatureVector] = {}
    vectors: dict[str, FeatureVector] = {}
    for correlation in correlations:
        detection = correlation.detection
        if detection.batch_id != batch_id:
            continue
        group = groups[detection.raw_id]
        if id(group) not in cache:
            cache[id(group)] = group_features(group)
        vectors[detection.raw_id] = feature_vector(correlation, cache[id(group)])
    return vectors
