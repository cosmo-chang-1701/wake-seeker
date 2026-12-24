"""管線設定載入：門檻一律由設定檔提供。"""

import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "pipeline.toml"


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


def load_pipeline_config(path: Path = DEFAULT_CONFIG_PATH) -> PipelineConfig:
    with path.open("rb") as handle:
        document = tomllib.load(handle)
    # 缺鍵或多鍵都會由 dataclass 建構子報錯，避免設定被默默忽略
    return PipelineConfig(**document["normalize"], **document["validation"])
