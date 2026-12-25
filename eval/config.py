"""評估設定載入：門檻一律由設定檔提供。"""

import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.toml"


@dataclass(frozen=True)
class EvalConfig:
    seeds: tuple[int, ...]
    min_precision: float
    min_recall: float
    gap_min_iou: float

    def __post_init__(self) -> None:
        for name in ("min_precision", "min_recall"):
            if not 0 <= getattr(self, name) <= 1:
                raise ValueError(f"{name} 必須介於 0 與 1 之間")
        # 下限為 0 時，完全不重疊的事件也會配對成功
        if not 0 < self.gap_min_iou <= 1:
            raise ValueError("gap_min_iou 必須大於 0 且不超過 1")


def load_eval_config(path: Path = DEFAULT_CONFIG_PATH) -> EvalConfig:
    with path.open("rb") as handle:
        document = tomllib.load(handle)
    # 缺鍵或多鍵都會由 dataclass 建構子報錯，避免設定被默默忽略
    return EvalConfig(**{**document, "seeds": tuple(document["seeds"])})
