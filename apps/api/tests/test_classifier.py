from dataclasses import replace

import pytest

from api.pipeline.classifier import RuleBaselineClassifier
from api.pipeline.config import load_pipeline_config

CONFIG = load_pipeline_config().classifier


def _features(confidence: float, similarity: float, signal: float) -> dict[str, float]:
    return {
        "correlation_confidence": confidence,
        "fingerprint_similarity": similarity,
        "signal_strength_dbm": signal,
    }


@pytest.mark.parametrize(
    ("features", "label", "expected"),
    [
        # 訊號 -71 dBm：(-71 + 95) / 30 = 0.8
        (_features(0.2, 0.1, -71.0), "unknown_target", (0.2, 0.64, 0.16)),
        (_features(0.1, 0.9, -71.0), "known_vessel", (0.9, 0.08, 0.02)),
        (_features(0.0, 0.0, -89.0), "noise", (0.0, 0.2, 0.8)),
        (_features(0.0, 0.0, -120.0), "noise", (0.0, 0.0, 1.0)),
        (_features(0.0, 0.0, -30.0), "unknown_target", (0.0, 1.0, 0.0)),
    ],
)
def test_hand_calculated_probabilities(
    features: dict[str, float], label: str, expected: tuple[float, float, float]
) -> None:
    prediction = RuleBaselineClassifier(CONFIG).predict(features)

    assert prediction.label == label
    assert list(prediction.probabilities) == ["known_vessel", "unknown_target", "noise"]
    assert list(prediction.probabilities.values()) == pytest.approx(list(expected))
    assert sum(prediction.probabilities.values()) == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("features", "label"),
    [
        (_features(0.5, 0.0, -65.0), "known_vessel"),
        (_features(0.0, 0.0, -80.0), "unknown_target"),
    ],
)
def test_ties_resolve_in_order(features: dict[str, float], label: str) -> None:
    assert RuleBaselineClassifier(CONFIG).predict(features).label == label


def test_config_change_gives_a_new_version() -> None:
    first = RuleBaselineClassifier(CONFIG)
    changed = RuleBaselineClassifier(replace(CONFIG, strong_signal_dbm=-60.0))

    assert first.name == "rule-baseline"
    assert first.version.startswith("1.0+") and len(first.version) == 12
    assert first.version == RuleBaselineClassifier(CONFIG).version
    assert changed.version != first.version


def test_inverted_signal_range_is_rejected() -> None:
    with pytest.raises(ValueError):
        replace(CONFIG, strong_signal_dbm=CONFIG.noise_floor_dbm)
