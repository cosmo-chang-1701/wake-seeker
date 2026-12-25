"""分類器介面與規則式基線。模型可替換，呼叫端只依賴 Classifier protocol。"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Literal, Protocol

from api.pipeline.config import ClassifierConfig
from api.pipeline.features import FEATURE_VERSION

Label = Literal["known_vessel", "unknown_target", "noise"]


@dataclass(frozen=True)
class Prediction:
    label: Label
    probabilities: dict[Label, float]


class Classifier(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def version(self) -> str: ...
    @property
    def feature_version(self) -> str: ...
    def predict(self, features: Mapping[str, float]) -> Prediction: ...


class RuleBaselineClassifier:
    def __init__(self, config: ClassifierConfig) -> None:
        self._config = config
        # 設定改變即視為新版本，推論紀錄才能區分不同門檻下的輸出
        document = json.dumps(asdict(config), sort_keys=True)
        self._version = "1.0+" + hashlib.sha256(document.encode("utf-8")).hexdigest()[:8]

    @property
    def name(self) -> str:
        return "rule-baseline"

    @property
    def version(self) -> str:
        return self._version

    @property
    def feature_version(self) -> str:
        return FEATURE_VERSION

    def predict(self, features: Mapping[str, float]) -> Prediction:
        known = max(features["correlation_confidence"], features["fingerprint_similarity"])
        span = self._config.strong_signal_dbm - self._config.noise_floor_dbm
        above_floor = features["signal_strength_dbm"] - self._config.noise_floor_dbm
        signal = min(1.0, max(0.0, above_floor / span))
        # 插入順序即同分時的優先順序：max 取第一個最大值
        probabilities: dict[Label, float] = {
            "known_vessel": known,
            "unknown_target": (1 - known) * signal,
            "noise": (1 - known) * (1 - signal),
        }
        return Prediction(max(probabilities, key=probabilities.__getitem__), probabilities)
