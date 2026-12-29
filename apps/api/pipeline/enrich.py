"""衍生特徵：相鄰點距離與推估航速、軌跡中斷旗標、距岸距離、訊號強度變化。"""

from collections.abc import Iterable
from dataclasses import dataclass

from api.pipeline.config import EnrichmentConfig
from api.pipeline.geo import METERS_PER_NAUTICAL_MILE, distance_to_polyline_m, haversine_m

_MS_PER_HOUR = 3_600_000


@dataclass(frozen=True)
class AisFix:
    raw_id: str
    batch_id: str
    mmsi: str
    event_time_ms: int
    lat: float
    lon: float
    sog: float
    cog: float
    ship_type: str


@dataclass(frozen=True)
class RfDetection:
    raw_id: str
    batch_id: str
    event_time_ms: int
    lat: float
    lon: float
    signal_strength_dbm: float
    position_uncertainty_m: float
    fingerprint_id: str | None


@dataclass(frozen=True)
class AisEnrichment:
    raw_id: str
    batch_id: str
    prev_raw_id: str | None
    elapsed_ms: int | None
    distance_m: float | None
    implied_speed_kn: float | None
    distance_to_shore_m: float
    is_gap: bool
    is_jump: bool
    segment_break: bool


@dataclass(frozen=True)
class RfEnrichment:
    raw_id: str
    batch_id: str
    prev_raw_id: str | None
    signal_delta_db: float | None
    distance_to_shore_m: float


def speed_kn(distance_m: float, elapsed_ms: int) -> float | None:
    """時間差為 0 時航速無定義。"""
    if elapsed_ms == 0:
        return None
    return distance_m / METERS_PER_NAUTICAL_MILE / (elapsed_ms / _MS_PER_HOUR)


def type_max_speed_kn(ship_type: str, config: EnrichmentConfig) -> float:
    """船型航速上限（未乘跳變倍率）；判斷「到不到得了」時須用此值。"""
    return config.max_speed_kn.get(ship_type, config.default_max_speed_kn)


def speed_limit_kn(ship_type: str, config: EnrichmentConfig) -> float:
    """判定跳變所用的航速門檻；下游呈現套用值時須引用此處，避免公式分歧。"""
    return config.jump_speed_factor * type_max_speed_kn(ship_type, config)


def _over_limit(
    distance_m: float, elapsed_ms: int, ship_type: str, config: EnrichmentConfig
) -> bool:
    speed = speed_kn(distance_m, elapsed_ms)
    # 同一時刻出現在兩個相距甚遠的位置即不可能，雖然算不出航速仍視為超限
    if speed is None:
        return distance_m > config.same_time_tolerance_m
    return speed > speed_limit_kn(ship_type, config)


def enrich_ais(fixes: Iterable[AisFix], config: EnrichmentConfig) -> list[AisEnrichment]:
    tracks: dict[str, list[AisFix]] = {}
    for fix in sorted(fixes, key=lambda f: (f.event_time_ms, f.raw_id)):
        tracks.setdefault(fix.mmsi, []).append(fix)
    return [row for track in tracks.values() for row in _enrich_track(track, config)]


def _enrich_track(track: list[AisFix], config: EnrichmentConfig) -> list[AisEnrichment]:
    rows: list[AisEnrichment] = []
    previous: AisFix | None = None
    # 跳變前的最後一個正常位置；用來辨認「跳回原軌跡」，避免一次偏離算成兩次事件
    anchor: AisFix | None = None
    jumped_at_ms = 0
    for fix in track:
        elapsed: int | None = None
        distance: float | None = None
        speed: float | None = None
        is_gap = is_jump = over = False
        if previous is not None:
            elapsed = fix.event_time_ms - previous.event_time_ms
            distance = haversine_m(previous.lat, previous.lon, fix.lat, fix.lon)
            speed = speed_kn(distance, elapsed)
            is_gap = elapsed > config.ais_gap_threshold_s * 1000
            over = _over_limit(distance, elapsed, fix.ship_type, config)
        if over and previous is not None:
            if fix.event_time_ms - jumped_at_ms > config.jump_return_window_s * 1000:
                anchor = None
            if anchor is not None and not _over_limit(
                haversine_m(anchor.lat, anchor.lon, fix.lat, fix.lon),
                fix.event_time_ms - anchor.event_time_ms,
                fix.ship_type,
                config,
            ):
                anchor = None
            else:
                is_jump = True
                anchor = previous
                jumped_at_ms = fix.event_time_ms
        rows.append(
            AisEnrichment(
                raw_id=fix.raw_id,
                batch_id=fix.batch_id,
                prev_raw_id=None if previous is None else previous.raw_id,
                elapsed_ms=elapsed,
                distance_m=distance,
                implied_speed_kn=speed,
                distance_to_shore_m=distance_to_polyline_m(fix.lat, fix.lon, config.coastline),
                is_gap=is_gap,
                is_jump=is_jump,
                segment_break=over or is_gap,
            )
        )
        previous = fix
    return rows


def enrich_rf(detections: Iterable[RfDetection], config: EnrichmentConfig) -> list[RfEnrichment]:
    last: dict[str, RfDetection] = {}
    rows: list[RfEnrichment] = []
    for detection in sorted(detections, key=lambda d: (d.event_time_ms, d.raw_id)):
        fingerprint = detection.fingerprint_id
        previous = None if fingerprint is None else last.get(fingerprint)
        rows.append(
            RfEnrichment(
                raw_id=detection.raw_id,
                batch_id=detection.batch_id,
                prev_raw_id=None if previous is None else previous.raw_id,
                signal_delta_db=None
                if previous is None
                else detection.signal_strength_dbm - previous.signal_strength_dbm,
                distance_to_shore_m=distance_to_polyline_m(
                    detection.lat, detection.lon, config.coastline
                ),
            )
        )
        if fingerprint is not None:
            last[fingerprint] = detection
    return rows
