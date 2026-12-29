"""管線設定載入：門檻一律由設定檔提供。"""

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "pipeline.toml"
# BIGINT 可保存的上限
BIGINT_MAX = 2**63 - 1


@dataclass(frozen=True)
class EnrichmentConfig:
    ais_gap_threshold_s: int
    jump_speed_factor: float
    default_max_speed_kn: float
    jump_return_window_s: int
    same_time_tolerance_m: float
    heartbeat_silence_s: int
    coastline: tuple[tuple[float, float], ...]
    max_speed_kn: dict[str, float]

    def __post_init__(self) -> None:
        # 負值會把同一位置的重複回報判為跳變；無限大或 NaN 則讓同時刻規則永遠不成立
        value = self.same_time_tolerance_m
        if not (math.isfinite(value) and value >= 0):
            raise ValueError(f"same_time_tolerance_m 必須是大於等於 0 的有限值，實際為 {value}")


@dataclass(frozen=True)
class CorrelationConfig:
    time_window_s: int
    gate_base_m: float
    gate_uncertainty_factor: float
    weight_spatial: float
    weight_temporal: float
    weight_fingerprint: float
    weight_course: float
    neutral_score: float
    high_threshold: float
    medium_threshold: float
    fingerprint_min_support: int
    fingerprint_min_share: float
    course_lookback_s: int

    def __post_init__(self) -> None:
        total = (
            self.weight_spatial
            + self.weight_temporal
            + self.weight_fingerprint
            + self.weight_course
        )
        # 權重合計不為 1 時信心值會超出 0–1，等級門檻即失去意義
        if not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=1e-9):
            raise ValueError(f"關聯權重合計必須為 1，實際為 {total}")
        # 負權重即使合計為 1，仍會讓信心值超出 0–1；NaN 的比較恆為否，一併擋下
        for name in (
            "weight_spatial",
            "weight_temporal",
            "weight_fingerprint",
            "weight_course",
            "neutral_score",
            "fingerprint_min_share",
        ):
            value = getattr(self, name)
            if not 0 <= value <= 1:
                raise ValueError(f"{name} 必須介於 0 與 1，實際為 {value}")
        # 門檻顛倒時中等級永遠不會出現，超出 0–1 時某些等級無法達到
        if not 0 <= self.medium_threshold <= self.high_threshold <= 1:
            raise ValueError(
                "門檻必須符合 0 ≤ medium_threshold ≤ high_threshold ≤ 1，實際為 "
                f"medium_threshold={self.medium_threshold}、high_threshold={self.high_threshold}"
            )


@dataclass(frozen=True)
class EventConfig:
    dark_signal_threshold_dbm: float
    gap_nearby_m: float
    gap_min_rf: int
    gap_track_points: int
    station_min_heartbeats: int
    station_positions: dict[str, tuple[float, float]]


@dataclass(frozen=True)
class ClassifierConfig:
    noise_floor_dbm: float
    strong_signal_dbm: float

    def __post_init__(self) -> None:
        # 兩者相等或顛倒時訊號分數無定義或方向相反
        if self.strong_signal_dbm <= self.noise_floor_dbm:
            raise ValueError("strong_signal_dbm 必須大於 noise_floor_dbm")


@dataclass(frozen=True)
class PipelineConfig:
    coordinate_decimals: int
    late_arrival_threshold_s: int
    epoch_milliseconds_threshold: int
    latitude_min: float
    latitude_max: float
    longitude_min: float
    longitude_max: float
    sog_min: float
    sog_max: float
    cog_min: float
    cog_max_exclusive: float
    freq_mhz_min_exclusive: float
    position_uncertainty_m_min_exclusive: float
    text_max_length: int
    signal_strength_dbm_min: float
    signal_strength_dbm_max: float
    freq_mhz_max: float
    position_uncertainty_m_max: float
    clock_offset_max_ms: int
    future_tolerance_s: int
    enrichment: EnrichmentConfig
    correlation: CorrelationConfig
    events: EventConfig
    classifier: ClassifierConfig

    def __post_init__(self) -> None:
        # 零或負值會讓正常資料大量隔離，小數與無限大會讓門檻失去意義，須於載入時即失敗
        for name in ("clock_offset_max_ms", "future_tolerance_s"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} 必須是正整數")
        # 通過驗證的偏移量會寫入 BIGINT 欄位
        if self.clock_offset_max_ms > BIGINT_MAX:
            raise ValueError(f"clock_offset_max_ms 不可超過 {BIGINT_MAX}")
        # 站台座標直接寫入事件，超出範圍須於載入時即失敗；NaN 的比較恆為否，一併擋下
        for station_id, (lat, lon) in self.events.station_positions.items():
            if not (
                self.latitude_min <= lat <= self.latitude_max
                and self.longitude_min <= lon <= self.longitude_max
            ):
                raise ValueError(f"站台 {station_id} 的座標超出範圍：({lat}, {lon})")


def load_pipeline_config(path: Path = DEFAULT_CONFIG_PATH) -> PipelineConfig:
    with path.open("rb") as handle:
        document = tomllib.load(handle)
    # 缺鍵或多鍵都會由 dataclass 建構子報錯，避免設定被默默忽略
    return PipelineConfig(
        **document["normalize"],
        **document["validation"],
        enrichment=_enrichment(document["enrichment"]),
        correlation=CorrelationConfig(**document["correlation"]),
        events=_events(document["events"]),
        classifier=ClassifierConfig(**document["classifier"]),
    )


def _events(section: dict[str, Any]) -> EventConfig:
    values = dict(section)
    # 解構為兩個值，座標寫錯長度時於載入即失敗
    if "station_positions" in values:
        values["station_positions"] = {
            station_id: (float(lat), float(lon))
            for station_id, (lat, lon) in values["station_positions"].items()
        }
    return EventConfig(**values)


def _enrichment(section: dict[str, Any]) -> EnrichmentConfig:
    values = dict(section)
    # TOML 陣列轉為 tuple，讓設定物件維持不可變
    if "coastline" in values:
        values["coastline"] = tuple((float(lat), float(lon)) for lat, lon in values["coastline"])
    return EnrichmentConfig(**values)
