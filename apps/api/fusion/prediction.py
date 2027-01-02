"""M6 短期軌跡推估、AIS 中斷外推（Coasting）與民用再獲取建議。"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from api.pipeline.geo import METERS_PER_NAUTICAL_MILE, dead_reckon
from api.pipeline.timeutil import parse_iso_ms

_SECONDS_PER_HOUR: Final = 3600.0
_SECONDS_PER_MINUTE: Final = 60.0
_CROSS_TRACK_FACTOR: Final = 0.7
_MIN_ELLIPSE_RADIUS_M: Final = 10.0

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class TrackFixInput:
    """預測與外推所需的單筆定位點與來源中繼資訊。"""

    lat: float
    lon: float
    sog_kn: float
    cog_deg: float
    position_at: str
    source: str
    station: str | None
    age_s: float | None
    uncertainty_m: float = 300.0
    track_id: str | None = None
    mmsi: str | None = None


@dataclass(frozen=True)
class PredictionPoint:
    horizon_s: int
    predicted_lat: float
    predicted_lon: float
    semi_major_m: float
    semi_minor_m: float
    bearing_deg: float


@dataclass(frozen=True)
class CoastingAssessment:
    is_coasting: bool
    gap_s: float
    coasting_threshold_s: float
    projected_lat: float
    projected_lon: float
    uncertainty_radius_m: float
    reacquisition_recommendations: tuple[str, ...]


def _validate_uncertainty_params(speed_sigma_kn: float, drift_sigma_m_per_min: float) -> None:
    if (
        isinstance(speed_sigma_kn, bool)
        or not isinstance(speed_sigma_kn, (int, float))
        or speed_sigma_kn < 0.0
        or not math.isfinite(speed_sigma_kn)
    ):
        raise ValueError("speed_sigma_kn 不可為負數或非有限數值")
    if (
        isinstance(drift_sigma_m_per_min, bool)
        or not isinstance(drift_sigma_m_per_min, (int, float))
        or drift_sigma_m_per_min < 0.0
        or not math.isfinite(drift_sigma_m_per_min)
    ):
        raise ValueError("drift_sigma_m_per_min 不可為負數或非有限數值")


def _validate_fix(fix: TrackFixInput) -> None:
    if not fix.source.strip():
        raise ValueError("source 不可為空")
    if not (-90.0 <= fix.lat <= 90.0) or not math.isfinite(fix.lat):
        raise ValueError("lat 必須介於 -90 與 90 之間")
    if not (-180.0 <= fix.lon <= 180.0) or not math.isfinite(fix.lon):
        raise ValueError("lon 必須介於 -180 與 180 之間")
    if fix.sog_kn < 0.0 or not math.isfinite(fix.sog_kn):
        raise ValueError("sog_kn 不可為負數或非有限數值")
    if not math.isfinite(fix.cog_deg):
        raise ValueError("cog_deg 必須為有限數值")
    if fix.uncertainty_m < 0.0 or not math.isfinite(fix.uncertainty_m):
        raise ValueError("uncertainty_m 不可為負數或非有限數值")
    if parse_iso_ms(fix.position_at) is None:
        raise ValueError(f"position_at 必須為含時區之 ISO 8601 時間字串：{fix.position_at}")


def _to_epoch_ms(moment: str | datetime) -> int:
    if isinstance(moment, str):
        parsed = parse_iso_ms(moment)
        if parsed is None:
            raise ValueError(f"無效的 ISO 8601 時間字串：{moment}")
        return parsed
    if moment.tzinfo is None:
        raise ValueError("datetime 參數必須包含時區資訊（UTC）")
    delta = moment.astimezone(UTC) - _EPOCH
    return delta.days * 86_400_000 + delta.seconds * 1000 + delta.microseconds // 1000


def _compute_ellipse_radii(
    *,
    base_uncertainty_m: float,
    horizon_s: float,
    speed_sigma_kn: float,
    drift_sigma_m_per_min: float,
) -> tuple[float, float]:
    speed_sigma_ms = speed_sigma_kn * METERS_PER_NAUTICAL_MILE / _SECONDS_PER_HOUR
    drift_m = drift_sigma_m_per_min * (horizon_s / _SECONDS_PER_MINUTE)
    along_growth = math.hypot(speed_sigma_ms * horizon_s, drift_m)
    cross_growth = drift_m * _CROSS_TRACK_FACTOR
    base = max(_MIN_ELLIPSE_RADIUS_M, base_uncertainty_m)
    semi_major_m = base + along_growth
    semi_minor_m = min(semi_major_m, base + cross_growth)
    return semi_major_m, semi_minor_m


def predict_track_positions(
    fix: TrackFixInput,
    *,
    horizons_s: Sequence[int] = (300, 900, 1800),
    speed_sigma_kn: float = 1.5,
    drift_sigma_m_per_min: float = 40.0,
) -> tuple[PredictionPoint, ...]:
    """沿大圓航向進行短期軌跡外推，並隨時間成長不確定橢圓半徑。"""
    _validate_fix(fix)
    if not horizons_s:
        raise ValueError("horizons_s 不可為空")
    _validate_uncertainty_params(speed_sigma_kn, drift_sigma_m_per_min)

    speed_ms = fix.sog_kn * METERS_PER_NAUTICAL_MILE / _SECONDS_PER_HOUR
    bearing_deg = fix.cog_deg % 360.0
    points: list[PredictionPoint] = []
    for raw_horizon in horizons_s:
        if isinstance(raw_horizon, bool) or raw_horizon <= 0:
            raise ValueError("horizons_s 內所有預測秒數必須為正整數")
        horizon_s = int(raw_horizon)
        distance_m = speed_ms * horizon_s
        pred_lat, pred_lon = dead_reckon(fix.lat, fix.lon, bearing_deg, distance_m)
        semi_major_m, semi_minor_m = _compute_ellipse_radii(
            base_uncertainty_m=fix.uncertainty_m,
            horizon_s=float(horizon_s),
            speed_sigma_kn=speed_sigma_kn,
            drift_sigma_m_per_min=drift_sigma_m_per_min,
        )
        points.append(
            PredictionPoint(
                horizon_s=horizon_s,
                predicted_lat=round(pred_lat, 6),
                predicted_lon=round(pred_lon, 6),
                semi_major_m=round(semi_major_m, 2),
                semi_minor_m=round(semi_minor_m, 2),
                bearing_deg=round(bearing_deg, 2),
            )
        )
    return tuple(points)


def assess_coasting(
    fix: TrackFixInput,
    *,
    now: str | datetime,
    coasting_threshold_s: float = 1800.0,
    speed_sigma_kn: float = 1.5,
    drift_sigma_m_per_min: float = 40.0,
) -> CoastingAssessment:
    """評估航跡是否處於 AIS 中斷外推狀態，並產生純民用海事再獲取建議。"""
    _validate_fix(fix)
    _validate_uncertainty_params(speed_sigma_kn, drift_sigma_m_per_min)
    if coasting_threshold_s <= 0.0 or not math.isfinite(coasting_threshold_s):
        raise ValueError("coasting_threshold_s 必須為正的有限數值")

    pos_ms = _to_epoch_ms(fix.position_at)
    now_ms = _to_epoch_ms(now)
    gap_s = max(0.0, (now_ms - pos_ms) / 1000.0)

    speed_ms = fix.sog_kn * METERS_PER_NAUTICAL_MILE / _SECONDS_PER_HOUR
    proj_lat, proj_lon = dead_reckon(fix.lat, fix.lon, fix.cog_deg % 360.0, speed_ms * gap_s)
    semi_major_m, _ = _compute_ellipse_radii(
        base_uncertainty_m=fix.uncertainty_m,
        horizon_s=gap_s,
        speed_sigma_kn=speed_sigma_kn,
        drift_sigma_m_per_min=drift_sigma_m_per_min,
    )
    is_coasting = gap_s > coasting_threshold_s
    recommendations: tuple[str, ...] = ()
    if is_coasting:
        radius_nm = round(semi_major_m / METERS_PER_NAUTICAL_MILE, 1)
        recommendations = (
            f"擴大 AIS 查詢邊界框，涵蓋推估位置周圍約 {radius_nm} 浬不確定範圍",
            "縮短 AIS 輪詢間隔以加速恢復民用船舶動態追蹤",
            "聯繫岸基測站確認接收健康狀態、遮蔽狀況與覆蓋率",
            "標記民用目視觀測建議區域，僅供海事交通與航安輔助參考",
        )

    return CoastingAssessment(
        is_coasting=is_coasting,
        gap_s=round(gap_s, 2),
        coasting_threshold_s=coasting_threshold_s,
        projected_lat=round(proj_lat, 6),
        projected_lon=round(proj_lon, 6),
        uncertainty_radius_m=round(semi_major_m, 2),
        reacquisition_recommendations=recommendations,
    )
