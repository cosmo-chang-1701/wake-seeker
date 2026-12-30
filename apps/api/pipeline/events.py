"""候選事件規則：純函式、不存取資料庫。系統只提出候選，處置由操作員決定。"""

import hashlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from api.pipeline.classifier import Prediction
from api.pipeline.config import EnrichmentConfig, EventConfig
from api.pipeline.enrich import speed_limit_kn, type_max_speed_kn
from api.pipeline.geo import METERS_PER_NAUTICAL_MILE, haversine_m
from api.pipeline.station_episodes import OwnedEpisode

EventType = Literal["dark_target", "ais_gap", "implausible_jump", "station_degraded"]
Role = Literal["subject", "evidence"]
EVENT_TYPES: tuple[EventType, ...] = (
    "ais_gap",
    "dark_target",
    "implausible_jump",
    "station_degraded",
)


@dataclass(frozen=True)
class TrackFix:
    raw_id: str
    mmsi: str
    event_time: str
    event_time_ms: int
    lat: float
    lon: float
    ship_type: str


@dataclass(frozen=True)
class TrackBreak:
    """AIS 軌跡中斷或跳變的關聯：before 為前一筆，after 為本筆。"""

    correlation_id: str
    before: TrackFix
    after: TrackFix
    is_gap: bool
    is_jump: bool
    elapsed_ms: int
    distance_m: float
    implied_speed_kn: float | None


@dataclass(frozen=True)
class RfObservation:
    """RF 偵測與其現行 rf_ais 關聯結果。"""

    correlation_id: str
    raw_id: str
    detection_id: str
    event_time: str
    event_time_ms: int
    lat: float
    lon: float
    position_uncertainty_m: float
    signal_strength_dbm: float
    fingerprint_id: str | None
    status: str
    fingerprint_mmsi: str | None
    gate_m: float
    candidate_count: int
    matched_mmsi: str | None


@dataclass(frozen=True)
class Link:
    correlation_id: str
    role: Role


@dataclass(frozen=True)
class EventDraft:
    event_type: EventType
    anchor_raw_id: str
    mmsi: str | None
    started_at: str
    started_at_ms: int
    ended_at: str
    ended_at_ms: int
    lat: float | None
    lon: float | None
    position_uncertainty_m: float | None
    confidence: float | None
    details: dict[str, Any]
    links: tuple[Link, ...]
    station_id: str | None = None

    @property
    def event_id(self) -> str:
        """只由類型與錨點決定，重跑才會落在同一列並保留處置狀態。"""
        key = f"{self.event_type}|{self.anchor_raw_id}"
        return "evt-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _interpolated_position(before: TrackFix, after: TrackFix, time_ms: int) -> tuple[float, float]:
    ratio = (time_ms - before.event_time_ms) / (after.event_time_ms - before.event_time_ms)
    # 經度差收斂到 [-180, 180)，跨換日線時才不會內插到地球另一側
    delta_lon = (after.lon - before.lon + 180.0) % 360.0 - 180.0
    lon = (before.lon + delta_lon * ratio + 180.0) % 360.0 - 180.0
    return before.lat + (after.lat - before.lat) * ratio, lon


def _near_expected_position(
    gap: TrackBreak, detection: RfObservation, config: EventConfig
) -> bool:
    lat, lon = _interpolated_position(gap.before, gap.after, detection.event_time_ms)
    return haversine_m(lat, lon, detection.lat, detection.lon) <= config.gap_nearby_m


def _reachable(gap: TrackBreak, detection: RfObservation, enrichment: EnrichmentConfig) -> bool:
    """中斷期間可能轉向而偏離直線；由中斷兩端都到得了的位置仍屬可能。"""
    # 兩端推估航速高於船型上限時（仍可能低於跳變門檻）改用推估值，否則整個事件會默默消失
    speed = max(type_max_speed_kn(gap.after.ship_type, enrichment), gap.implied_speed_kn or 0.0)
    metres_per_second = speed * METERS_PER_NAUTICAL_MILE / 3600
    return all(
        haversine_m(end.lat, end.lon, detection.lat, detection.lon)
        <= metres_per_second * abs(detection.event_time_ms - end.event_time_ms) / 1000
        + detection.gate_m
        for end in (gap.before, gap.after)
    )


def _evidence_basis(
    gap: TrackBreak,
    detection: RfObservation,
    config: EventConfig,
    enrichment: EnrichmentConfig,
) -> str | None:
    if not gap.before.event_time_ms < detection.event_time_ms < gap.after.event_time_ms:
        return None
    # 已關聯到他船的偵測即使指紋相符，也是他船的訊號
    if detection.matched_mmsi not in (None, gap.after.mmsi):
        return None
    if detection.fingerprint_mmsi == gap.after.mmsi:
        # 指紋相符時，靠近推算位置或兩端皆可達任一成立即可，寬於無指紋的距離佐證
        possible = _near_expected_position(gap, detection, config) or _reachable(
            gap, detection, enrichment
        )
        return "fingerprint" if possible else None
    # 指紋不屬本船或已關聯定位的偵測另有歸屬，不能僅憑距離當作佐證
    if detection.fingerprint_id is not None or detection.status != "unmatched":
        return None
    return "nearby" if _near_expected_position(gap, detection, config) else None


def detect_ais_gaps(
    breaks: Sequence[TrackBreak],
    detections: Sequence[RfObservation],
    tracks: Mapping[str, Sequence[TrackFix]],
    config: EventConfig,
    enrichment: EnrichmentConfig,
) -> list[EventDraft]:
    """tracks 為各 MMSI 依 (event_time_ms, raw_id) 遞增的定位。"""
    ordered = sorted(detections, key=lambda d: (d.event_time_ms, d.raw_id))
    drafts: list[EventDraft] = []
    for gap in breaks:
        if not gap.is_gap:
            continue
        evidence = [
            (d, basis)
            for d in ordered
            if (basis := _evidence_basis(gap, d, config, enrichment))
        ]
        if len(evidence) >= config.gap_min_rf:
            drafts.append(_gap_draft(gap, evidence, tracks[gap.after.mmsi], config, enrichment))
    return drafts


def _gap_draft(
    gap: TrackBreak,
    evidence: Sequence[tuple[RfObservation, str]],
    track: Sequence[TrackFix],
    config: EventConfig,
    enrichment: EnrichmentConfig,
) -> EventDraft:
    before, after = gap.before, gap.after
    points = config.gap_track_points
    earlier = [
        f.raw_id
        for f in track
        if (f.event_time_ms, f.raw_id) <= (before.event_time_ms, before.raw_id)
    ]
    later = [
        f.raw_id
        for f in track
        if (f.event_time_ms, f.raw_id) >= (after.event_time_ms, after.raw_id)
    ]
    return EventDraft(
        event_type="ais_gap",
        anchor_raw_id=after.raw_id,
        mmsi=after.mmsi,
        started_at=before.event_time,
        started_at_ms=before.event_time_ms,
        ended_at=after.event_time,
        ended_at_ms=after.event_time_ms,
        lat=before.lat,
        lon=before.lon,
        position_uncertainty_m=None,
        confidence=None,
        details={
            "duration_s": gap.elapsed_ms / 1000,
            "threshold_s": enrichment.ais_gap_threshold_s,
            "evidence": [
                {"raw_id": d.raw_id, "detection_id": d.detection_id, "basis": basis}
                for d, basis in evidence
            ],
            "track_before": earlier[-points:] if points > 0 else [],
            "track_after": later[:points],
        },
        links=(
            Link(gap.correlation_id, "subject"),
            *(Link(d.correlation_id, "evidence") for d, _ in evidence),
        ),
    )


def detect_dark_targets(
    detections: Sequence[RfObservation],
    predictions: Mapping[str, Prediction],
    model: tuple[str, str],
    gap_evidence: Collection[str],
    config: EventConfig,
) -> list[EventDraft]:
    """gap_evidence 為已作為 ais_gap 佐證的關聯代號；分類結果只提供信心值，不決定事件是否成立。"""
    return [
        _dark_draft(d, predictions[d.raw_id], model, config)
        for d in detections
        if d.status == "unmatched"
        and d.signal_strength_dbm > config.dark_signal_threshold_dbm
        and d.correlation_id not in gap_evidence
    ]


def _dark_draft(
    detection: RfObservation,
    prediction: Prediction,
    model: tuple[str, str],
    config: EventConfig,
) -> EventDraft:
    model_name, model_version = model
    return EventDraft(
        event_type="dark_target",
        anchor_raw_id=detection.raw_id,
        mmsi=None,
        started_at=detection.event_time,
        started_at_ms=detection.event_time_ms,
        ended_at=detection.event_time,
        ended_at_ms=detection.event_time_ms,
        lat=detection.lat,
        lon=detection.lon,
        position_uncertainty_m=detection.position_uncertainty_m,
        confidence=prediction.probabilities["unknown_target"],
        details={
            "signal_strength_dbm": detection.signal_strength_dbm,
            "threshold_dbm": config.dark_signal_threshold_dbm,
            "gate_m": detection.gate_m,
            "candidate_count": detection.candidate_count,
            "label": prediction.label,
            "probabilities": prediction.probabilities,
            "model_name": model_name,
            "model_version": model_version,
        },
        links=(Link(detection.correlation_id, "subject"),),
    )


def detect_jumps(breaks: Sequence[TrackBreak], enrichment: EnrichmentConfig) -> list[EventDraft]:
    return [_jump_draft(b, enrichment) for b in breaks if b.is_jump]


def _jump_draft(jump: TrackBreak, enrichment: EnrichmentConfig) -> EventDraft:
    fix = jump.after
    return EventDraft(
        event_type="implausible_jump",
        anchor_raw_id=fix.raw_id,
        mmsi=fix.mmsi,
        started_at=fix.event_time,
        started_at_ms=fix.event_time_ms,
        ended_at=fix.event_time,
        ended_at_ms=fix.event_time_ms,
        lat=fix.lat,
        lon=fix.lon,
        position_uncertainty_m=None,
        confidence=None,
        details={
            "implied_speed_kn": jump.implied_speed_kn,
            "speed_limit_kn": speed_limit_kn(fix.ship_type, enrichment),
            "distance_m": jump.distance_m,
            # 同一時刻算不出航速，改以距離判定。此值取自 serve 執行當下的設定，而跳變判定在
            # enrich_correlate；調整設定後兩個階段都須重跑，否則可能與判定所用的門檻不同
            "same_time_tolerance_m": (
                enrichment.same_time_tolerance_m if jump.implied_speed_kn is None else None
            ),
            "elapsed_s": jump.elapsed_ms / 1000,
            "previous_raw_id": jump.before.raw_id,
        },
        links=(Link(jump.correlation_id, "subject"),),
    )


def detect_station_degraded(
    episodes: Sequence[OwnedEpisode], config: EventConfig
) -> list[EventDraft]:
    """門檻以整段期間的異常心跳計算，跨批次延續的期間才不會因切分而漏報。"""
    return [
        _station_draft(owned, config)
        for owned in episodes
        if len(owned.episode.abnormal) >= config.station_min_heartbeats
    ]


def _station_draft(owned: OwnedEpisode, config: EventConfig) -> EventDraft:
    episode, anchor = owned.episode, owned.anchor
    closing = episode.closing
    # 未列於設定的站台沒有座標，仍須提出事件
    lat, lon = config.station_positions.get(episode.station_id, (None, None))
    return EventDraft(
        event_type="station_degraded",
        anchor_raw_id=anchor.raw_id,
        mmsi=None,
        started_at=anchor.event_time,
        started_at_ms=anchor.event_time_ms,
        ended_at=closing.event_time,
        ended_at_ms=closing.event_time_ms,
        lat=lat,
        lon=lon,
        position_uncertainty_m=None,
        confidence=None,
        details={
            # duration_s 自本批次的 anchor 起算；下列心跳筆數與最大緩衝量則涵蓋整段期間
            # （含先前批次持有者），跨批次延續時兩者的範圍不同
            "duration_s": (closing.event_time_ms - anchor.event_time_ms) / 1000,
            "abnormal_heartbeats": len(episode.abnormal),
            "offline_heartbeats": sum(h.status == "offline" for h in episode.abnormal),
            "min_heartbeats": config.station_min_heartbeats,
            "max_buffered_records": max(h.buffered_records for h in episode.abnormal),
            "recovered": episode.recovery is not None,
        },
        links=(Link(owned.correlation_id, "subject"),),
        station_id=episode.station_id,
    )
