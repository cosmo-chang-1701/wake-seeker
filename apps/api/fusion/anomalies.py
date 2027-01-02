"""M6 五類確定性民用海事異常候選偵測器。"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from api.fusion.features import DataMode
from api.pipeline.geo import haversine_m

AnomalyType = Literal[
    "ais_gap",
    "abnormal_dwell",
    "sudden_speed_drop",
    "loitering",
    "rendezvous",
]


@dataclass(frozen=True)
class TrackSamplePoint:
    """用於異常偵測之單筆船舶時序定位點。"""

    mmsi: str
    lat: float
    lon: float
    sog_kn: float
    cog_deg: float
    position_at: str
    position_at_ms: int
    source: str
    station: str | None
    age_s: float | None


@dataclass(frozen=True)
class AnomalyConfig:
    """異常候選偵測之可調經驗閾值（僅作為待人工覆核候選篩選）。"""

    ais_gap_min_s: float = 1800.0
    abnormal_dwell_min_s: float = 7200.0
    abnormal_dwell_radius_m: float = 500.0
    abnormal_dwell_max_sog_kn: float = 1.0
    sudden_speed_drop_min_delta_kn: float = 8.0
    sudden_speed_drop_max_window_s: float = 900.0
    loitering_min_duration_s: float = 3600.0
    loitering_max_radius_m: float = 1200.0
    loitering_min_path_to_radius_ratio: float = 2.0
    loitering_min_points: int = 3
    rendezvous_max_distance_m: float = 500.0
    rendezvous_max_time_diff_s: float = 600.0
    rendezvous_max_sog_kn: float = 3.0


@dataclass(frozen=True)
class AnomalyCandidate:
    anomaly_id: str
    anomaly_type: AnomalyType
    mmsi: str
    secondary_mmsi: str | None
    started_at: str
    ended_at: str
    lat: float
    lon: float
    score: float
    summary: str
    source: str
    station: str | None
    position_at: str
    age_s: float | None
    data_mode: DataMode


def _make_anomaly_id(
    anomaly_type: AnomalyType,
    mmsi: str,
    secondary_mmsi: str | None,
    started_at: str,
    ended_at: str,
) -> str:
    payload = f"{anomaly_type}|{mmsi}|{secondary_mmsi or ''}|{started_at}|{ended_at}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return f"anm-{digest}"


def _clamp_score(value: float) -> float:
    return round(min(1.0, max(0.05, value)), 4)


def _wrap_lon_180(lon: float) -> float:
    """將經度收斂回 [-180, 180)。"""
    return ((lon + 180.0) % 360.0) - 180.0


def _mean_longitude_deg(lons: Sequence[float]) -> float:
    """以首點為參考展開經度差再平均，避免跨越國際換日線時中點跳到 0°。"""
    ref = lons[0]
    mean_offset = sum(_wrap_lon_180(lon - ref) for lon in lons) / len(lons)
    return _wrap_lon_180(ref + mean_offset)


def _detect_ais_gaps(
    mmsi: str,
    ordered: Sequence[TrackSamplePoint],
    data_mode: DataMode,
    config: AnomalyConfig,
) -> list[AnomalyCandidate]:
    found: list[AnomalyCandidate] = []
    for prev, curr in zip(ordered, ordered[1:], strict=False):
        gap_s = (curr.position_at_ms - prev.position_at_ms) / 1000.0
        if gap_s >= config.ais_gap_min_s:
            score = _clamp_score(gap_s / (config.ais_gap_min_s * 3.0))
            found.append(
                AnomalyCandidate(
                    anomaly_id=_make_anomaly_id(
                        "ais_gap", mmsi, None, prev.position_at, curr.position_at
                    ),
                    anomaly_type="ais_gap",
                    mmsi=mmsi,
                    secondary_mmsi=None,
                    started_at=prev.position_at,
                    ended_at=curr.position_at,
                    lat=curr.lat,
                    lon=curr.lon,
                    score=score,
                    summary=f"AIS 訊號中斷 {round(gap_s / 60.0, 1)} 分鐘",
                    source=curr.source,
                    station=curr.station,
                    position_at=curr.position_at,
                    age_s=curr.age_s,
                    data_mode=data_mode,
                )
            )
    return found


def _detect_abnormal_dwell(
    mmsi: str,
    ordered: Sequence[TrackSamplePoint],
    data_mode: DataMode,
    config: AnomalyConfig,
) -> list[AnomalyCandidate]:
    found: list[AnomalyCandidate] = []
    anchor: TrackSamplePoint | None = None
    last_dwell: TrackSamplePoint | None = None

    def flush() -> None:
        nonlocal anchor, last_dwell
        if anchor is not None and last_dwell is not None:
            duration_s = (last_dwell.position_at_ms - anchor.position_at_ms) / 1000.0
            if duration_s >= config.abnormal_dwell_min_s:
                score = _clamp_score(duration_s / (config.abnormal_dwell_min_s * 2.5))
                found.append(
                    AnomalyCandidate(
                        anomaly_id=_make_anomaly_id(
                            "abnormal_dwell", mmsi, None, anchor.position_at, last_dwell.position_at
                        ),
                        anomaly_type="abnormal_dwell",
                        mmsi=mmsi,
                        secondary_mmsi=None,
                        started_at=anchor.position_at,
                        ended_at=last_dwell.position_at,
                        lat=last_dwell.lat,
                        lon=last_dwell.lon,
                        score=score,
                        summary=f"低速異常滯留 {round(duration_s / 60.0, 1)} 分鐘",
                        source=last_dwell.source,
                        station=last_dwell.station,
                        position_at=last_dwell.position_at,
                        age_s=last_dwell.age_s,
                        data_mode=data_mode,
                    )
                )
        anchor = None
        last_dwell = None

    for point in ordered:
        if point.sog_kn <= config.abnormal_dwell_max_sog_kn:
            if anchor is None:
                anchor = point
                last_dwell = point
            elif (
                haversine_m(anchor.lat, anchor.lon, point.lat, point.lon)
                <= config.abnormal_dwell_radius_m
            ):
                last_dwell = point
            else:
                flush()
                anchor = point
                last_dwell = point
        else:
            flush()
    flush()
    return found


def _detect_sudden_speed_drops(
    mmsi: str,
    ordered: Sequence[TrackSamplePoint],
    data_mode: DataMode,
    config: AnomalyConfig,
) -> list[AnomalyCandidate]:
    found: list[AnomalyCandidate] = []
    for prev, curr in zip(ordered, ordered[1:], strict=False):
        dt_s = (curr.position_at_ms - prev.position_at_ms) / 1000.0
        drop_kn = prev.sog_kn - curr.sog_kn
        if 0.0 < dt_s <= config.sudden_speed_drop_max_window_s and (
            drop_kn >= config.sudden_speed_drop_min_delta_kn
        ):
            score = _clamp_score(drop_kn / (config.sudden_speed_drop_min_delta_kn * 2.0))
            found.append(
                AnomalyCandidate(
                    anomaly_id=_make_anomaly_id(
                        "sudden_speed_drop", mmsi, None, prev.position_at, curr.position_at
                    ),
                    anomaly_type="sudden_speed_drop",
                    mmsi=mmsi,
                    secondary_mmsi=None,
                    started_at=prev.position_at,
                    ended_at=curr.position_at,
                    lat=curr.lat,
                    lon=curr.lon,
                    score=score,
                    summary=(
                        f"於 {round(dt_s, 0):.0f} 秒內航速驟降 {round(drop_kn, 1)} 節"
                    ),
                    source=curr.source,
                    station=curr.station,
                    position_at=curr.position_at,
                    age_s=curr.age_s,
                    data_mode=data_mode,
                )
            )
    return found


def _detect_loitering(
    mmsi: str,
    ordered: Sequence[TrackSamplePoint],
    data_mode: DataMode,
    config: AnomalyConfig,
) -> list[AnomalyCandidate]:
    """偵測在有限半徑內反覆折返徘徊之軌跡（總航程遠大於空間分散半徑）。"""
    if len(ordered) < config.loitering_min_points:
        return []
    found: list[AnomalyCandidate] = []
    start = 0
    while start < len(ordered) - config.loitering_min_points + 1:
        end = start
        path_m = 0.0
        while end + 1 < len(ordered):
            candidate = ordered[end + 1]
            # 僅考量以起點為中心之有界範圍
            if (
                haversine_m(ordered[start].lat, ordered[start].lon, candidate.lat, candidate.lon)
                <= config.loitering_max_radius_m
            ):
                path_m += haversine_m(
                    ordered[end].lat, ordered[end].lon, candidate.lat, candidate.lon
                )
                end += 1
            else:
                break

        window_len = end - start + 1
        if window_len >= config.loitering_min_points:
            window = ordered[start : end + 1]
            duration_s = (window[-1].position_at_ms - window[0].position_at_ms) / 1000.0
            centroid_lat = sum(p.lat for p in window) / window_len
            centroid_lon = _mean_longitude_deg([p.lon for p in window])
            max_radius = max(
                haversine_m(centroid_lat, centroid_lon, p.lat, p.lon) for p in window
            )
            ratio = path_m / max(1.0, max_radius)
            if (
                duration_s >= config.loitering_min_duration_s
                and ratio >= config.loitering_min_path_to_radius_ratio
            ):
                last = window[-1]
                score = _clamp_score(
                    0.5 * (duration_s / (config.loitering_min_duration_s * 2.0))
                    + 0.5 * (ratio / (config.loitering_min_path_to_radius_ratio * 2.0))
                )
                found.append(
                    AnomalyCandidate(
                        anomaly_id=_make_anomaly_id(
                            "loitering", mmsi, None, window[0].position_at, last.position_at
                        ),
                        anomaly_type="loitering",
                        mmsi=mmsi,
                        secondary_mmsi=None,
                        started_at=window[0].position_at,
                        ended_at=last.position_at,
                        lat=round(centroid_lat, 6),
                        lon=round(centroid_lon, 6),
                        score=score,
                        summary=(
                            f"區域徘徊 {round(duration_s / 60.0, 1)} 分鐘"
                            f"（路徑/半徑比 {round(ratio, 2)}）"
                        ),
                        source=last.source,
                        station=last.station,
                        position_at=last.position_at,
                        age_s=last.age_s,
                        data_mode=data_mode,
                    )
                )
                start = end + 1
                continue
        start += 1
    return found


def _detect_rendezvous(
    points: Sequence[TrackSamplePoint],
    data_mode: DataMode,
    config: AnomalyConfig,
) -> list[AnomalyCandidate]:
    """偵測兩艘不同船舶於近時、近距且均為低速狀態下之會合候選。"""
    ordered = sorted(points, key=lambda p: (p.position_at_ms, p.mmsi))
    seen_pairs: set[tuple[str, str]] = set()
    found: list[AnomalyCandidate] = []
    max_diff_ms = int(config.rendezvous_max_time_diff_s * 1000)

    for idx, first in enumerate(ordered):
        if first.sog_kn > config.rendezvous_max_sog_kn:
            continue
        for jdx in range(idx + 1, len(ordered)):
            second = ordered[jdx]
            if second.position_at_ms - first.position_at_ms > max_diff_ms:
                break
            if second.mmsi == first.mmsi or second.sog_kn > config.rendezvous_max_sog_kn:
                continue
            pair = (first.mmsi, second.mmsi) if first.mmsi < second.mmsi else (
                second.mmsi,
                first.mmsi,
            )
            if pair in seen_pairs:
                continue
            dist_m = haversine_m(first.lat, first.lon, second.lat, second.lon)
            if dist_m <= config.rendezvous_max_distance_m:
                seen_pairs.add(pair)
                later = second if second.position_at_ms >= first.position_at_ms else first
                earlier = first if later is second else second
                proximity = 1.0 - (dist_m / max(1.0, config.rendezvous_max_distance_m))
                score = _clamp_score(0.55 + 0.45 * proximity)
                found.append(
                    AnomalyCandidate(
                        anomaly_id=_make_anomaly_id(
                            "rendezvous",
                            pair[0],
                            pair[1],
                            earlier.position_at,
                            later.position_at,
                        ),
                        anomaly_type="rendezvous",
                        mmsi=pair[0],
                        secondary_mmsi=pair[1],
                        started_at=earlier.position_at,
                        ended_at=later.position_at,
                        lat=round((first.lat + second.lat) / 2.0, 6),
                        lon=round(_mean_longitude_deg((first.lon, second.lon)), 6),
                        score=score,
                        summary=(
                            f"低速近距會合候選（{pair[0]} / {pair[1]}，"
                            f"相距 {round(dist_m, 0):.0f} 公尺）"
                        ),
                        source=later.source,
                        station=later.station,
                        position_at=later.position_at,
                        age_s=later.age_s,
                        data_mode=data_mode,
                    )
                )
    return found


def detect_all_anomalies(
    points: Sequence[TrackSamplePoint],
    *,
    data_mode: DataMode,
    config: AnomalyConfig = AnomalyConfig(),
) -> tuple[AnomalyCandidate, ...]:
    """對輸入定位點集合執行全部五類異常候選偵測，輸出具確定順序。"""
    if not points:
        return ()

    grouped: dict[str, list[TrackSamplePoint]] = defaultdict(list)
    for point in points:
        grouped[point.mmsi].append(point)

    anomalies: list[AnomalyCandidate] = []
    for mmsi in sorted(grouped):
        ordered = sorted(grouped[mmsi], key=lambda p: (p.position_at_ms, p.position_at))
        anomalies.extend(_detect_ais_gaps(mmsi, ordered, data_mode, config))
        anomalies.extend(_detect_abnormal_dwell(mmsi, ordered, data_mode, config))
        anomalies.extend(_detect_sudden_speed_drops(mmsi, ordered, data_mode, config))
        anomalies.extend(_detect_loitering(mmsi, ordered, data_mode, config))

    anomalies.extend(_detect_rendezvous(points, data_mode, config))
    anomalies.sort(key=lambda item: (item.started_at, item.anomaly_type, item.anomaly_id))
    return tuple(anomalies)
