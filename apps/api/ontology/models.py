"""M5 民用海事本體層與航跡模型：型別、狀態機與不確定性橢圓計算。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from api.pipeline.geo import haversine_m

ONTOLOGY_SCHEMA_VERSION: Final = 1
REVERTIBLE_LINEAGE_KINDS: Final[frozenset[str]] = frozenset(
    {"status_change", "merge", "split", "close"}
)

TrackStatus = Literal["tentative", "confirmed", "coasting", "closed"]
LineageEventKind = Literal[
    "create",
    "status_change",
    "merge",
    "split",
    "close",
    "revert",
    "association_decision",
]
AssociationStatus = Literal["suggested", "confirmed", "rejected"]
AssociationDecision = Literal["confirmed", "rejected"]
StationHealth = Literal["healthy", "degraded", "offline"]
AssetType = Literal["sensor_station", "uav", "patrol_vessel", "shore_station"]
AssetAvailability = Literal["available", "busy", "maintenance", "offline"]
TaskStatus = Literal["draft", "approved", "in_progress", "completed", "cancelled"]

# 明確的航跡狀態轉移規則：closed 為終態，僅能透過 revert 還原至先前狀態
ALLOWED_TRACK_TRANSITIONS: Final[Mapping[TrackStatus, tuple[TrackStatus, ...]]] = {
    "tentative": ("confirmed", "coasting", "closed"),
    "confirmed": ("coasting", "closed"),
    "coasting": ("confirmed", "closed"),
    "closed": (),
}

# 預設名義誤差（公尺）；經驗值，用於單筆 AIS 或最小不確定性下限
DEFAULT_AIS_SEMI_MAJOR_M: Final = 25.0
DEFAULT_AIS_SEMI_MINOR_M: Final = 15.0
MIN_UNCERTAINTY_M: Final = 10.0


@dataclass(frozen=True)
class UncertaintyEllipse:
    """航跡位置不確定性橢圓（半長軸、半短軸與主軸方位角 [0, 360)）。"""

    semi_major_m: float
    semi_minor_m: float
    bearing_deg: float


@dataclass(frozen=True)
class TrackSummary:
    track_id: str
    status: TrackStatus
    vessel_mmsi: str | None
    emitter_id: str | None
    last_lat: float
    last_lon: float
    last_sog: float | None
    last_cog: float | None
    last_position_at: str
    last_position_at_ms: int
    last_source: str
    last_station: str | None
    last_age_s: float | None
    uncertainty: UncertaintyEllipse
    confidence: float
    created_by: str
    created_at: str
    updated_at: str
    reason: str
    merged_into_track_id: str | None
    schema_version: int
    detection_count: int = 0


@dataclass(frozen=True)
class DetectionView:
    detection_id: str
    raw_id: str
    source: str
    station: str | None
    position_at: str
    position_at_ms: int
    received_at: str
    age_s: float | None
    lat: float
    lon: float
    sog: float | None
    cog: float | None
    confidence: float | None
    original_track_id: str | None
    current_track_id: str | None
    emitter_id: str | None
    mmsi: str | None
    created_at: str
    schema_version: int


@dataclass(frozen=True)
class LineageEventView:
    lineage_id: str
    event_kind: LineageEventKind
    primary_track_id: str
    secondary_track_id: str | None
    detection_ids: tuple[str, ...]
    previous_snapshot: dict[str, object]
    new_snapshot: dict[str, object]
    reverted_lineage_id: str | None
    actor: str
    reason: str
    confidence: float | None
    created_at: str
    schema_version: int


@dataclass(frozen=True)
class AssociationView:
    association_id: str
    track_id: str
    vessel_mmsi: str | None
    emitter_id: str | None
    status: AssociationStatus
    confidence: float
    reason: str
    evidence: dict[str, object]
    proposed_by: str
    proposed_at: str
    decided_by: str | None
    decided_at: str | None
    decision_reason: str | None
    schema_version: int


@dataclass(frozen=True)
class EmitterView:
    emitter_id: str
    fingerprint_id: str
    freq_band_mhz: str | None
    feature_version: str
    schema_version: int
    created_at: str
    created_by: str


@dataclass(frozen=True)
class AssetView:
    asset_id: str
    name: str
    asset_type: AssetType
    availability: AssetAvailability
    lat: float | None
    lon: float | None
    synthetic_cost: float
    is_synthetic: bool
    updated_at: str
    schema_version: int


@dataclass(frozen=True)
class LinkedEventView:
    event_id: str
    event_type: str
    status: str
    started_at: str
    ended_at: str
    lat: float | None
    lon: float | None
    confidence: float | None
    is_current: bool


@dataclass(frozen=True)
class TimelineEntry:
    entry_kind: Literal["detection", "lineage", "association", "event"]
    timestamp: str
    summary: str
    source: str | None
    station: str | None
    position_at: str | None
    age_s: float | None
    actor: str | None
    reference_id: str
    details: dict[str, object]


@dataclass(frozen=True)
class TrackDetailView:
    track: TrackSummary
    detections: tuple[DetectionView, ...]
    events: tuple[LinkedEventView, ...]
    associations: tuple[AssociationView, ...]
    lineage: tuple[LineageEventView, ...]


@dataclass(frozen=True)
class SyncResult:
    batch_id: str
    emitters_created: int
    stations_upserted: int
    detections_created: int
    tracks_created: int
    tracks_updated: int
    associations_created: int
    events_linked: int
    schema_version: int = ONTOLOGY_SCHEMA_VERSION


@dataclass(frozen=True)
class TrackGroupingMetrics:
    """合成資料上同船 AIS+RF 航跡分群準確度評估結果（不代表真實海域表現）。"""

    batch_id: str
    is_synthetic: bool
    note: str
    total_detections: int
    total_true_entities: int
    total_predicted_tracks: int
    purity: float
    pair_precision: float
    pair_recall: float
    pair_f1: float
    true_positive_pairs: int
    same_predicted_pairs: int
    same_true_pairs: int
    misattributed_samples: tuple[dict[str, object], ...]


def compute_uncertainty_ellipse(
    points: Sequence[tuple[float, float]],
    *,
    rf_uncertainties_m: Sequence[float] = (),
) -> UncertaintyEllipse:
    """依定位點分布與 RF 位置誤差估算不確定性橢圓。

    回傳值保證 semi_major_m >= semi_minor_m >= MIN_UNCERTAINTY_M，
    bearing_deg 位於 [0, 360)。
    """
    baseline = (
        max(rf_uncertainties_m)
        if rf_uncertainties_m
        else DEFAULT_AIS_SEMI_MAJOR_M
    )
    if len(points) < 2:
        semi_major = max(MIN_UNCERTAINTY_M, round(baseline, 2))
        semi_minor = max(
            MIN_UNCERTAINTY_M,
            round(min(semi_major, DEFAULT_AIS_SEMI_MINOR_M if not rf_uncertainties_m else baseline * 0.85), 2),
        )
        return UncertaintyEllipse(
            semi_major_m=semi_major,
            semi_minor_m=semi_minor,
            bearing_deg=0.0,
        )

    center_lat = sum(lat for lat, _ in points) / len(points)
    center_lon = sum(lon for _, lon in points) / len(points)
    scale_lon = max(1e-6, math.cos(math.radians(center_lat)))
    rad_to_m = 6_371_000.0 * math.pi / 180.0

    # 只使用局部投影計算協方差主軸，避免對極與經度縮放扭曲
    coords = [
        ((lon - center_lon) * rad_to_m * scale_lon, (lat - center_lat) * rad_to_m)
        for lat, lon in points
    ]
    n = float(len(coords))
    var_x = sum(x * x for x, _ in coords) / n
    var_y = sum(y * y for _, y in coords) / n
    cov_xy = sum(x * y for x, y in coords) / n

    trace = var_x + var_y
    diff = var_x - var_y
    disc = math.sqrt(max(0.0, diff * diff + 4.0 * cov_xy * cov_xy))
    eig_major = max(0.0, 0.5 * (trace + disc))
    eig_minor = max(0.0, 0.5 * (trace - disc))

    # 限制過度膨脹：長航程船舶不確定性以鄰近基準為主，取最近兩點距離之半作為上界參考
    recent_spread = haversine_m(points[-2][0], points[-2][1], points[-1][0], points[-1][1])
    capped_major = min(math.sqrt(eig_major), max(baseline, recent_spread * 0.5))
    capped_minor = min(math.sqrt(eig_minor), capped_major)

    semi_major = max(MIN_UNCERTAINTY_M, baseline, capped_major)
    semi_minor = max(
        MIN_UNCERTAINTY_M,
        min(semi_major, max(DEFAULT_AIS_SEMI_MINOR_M if not rf_uncertainties_m else baseline * 0.85, capped_minor)),
    )

    if abs(cov_xy) < 1e-9 and abs(diff) < 1e-9:
        bearing_deg = 0.0
    else:
        # 數學角（東=0, 北=90）轉為海事方位角（北=0, 東=90）
        vx = cov_xy if abs(cov_xy) >= 1e-9 else (1.0 if var_x >= var_y else 0.0)
        vy = (eig_major - var_x) if abs(cov_xy) >= 1e-9 else (0.0 if var_x >= var_y else 1.0)
        bearing_deg = (90.0 - math.degrees(math.atan2(vy, vx))) % 180.0

    return UncertaintyEllipse(
        semi_major_m=round(semi_major, 2),
        semi_minor_m=round(semi_minor, 2),
        bearing_deg=round(bearing_deg, 2),
    )
