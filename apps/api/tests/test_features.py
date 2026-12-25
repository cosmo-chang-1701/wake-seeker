import json

import pytest

from api.pipeline.config import load_pipeline_config
from api.pipeline.correlate import correlate_rf
from api.pipeline.enrich import AisFix, RfDetection
from api.pipeline.features import build_vectors

CONFIG = load_pipeline_config().correlation
_HOUR = 3_600_000


def _rf(
    name: str, time_ms: int, signal: float, fingerprint: str | None, lat: float, batch: str = "b"
) -> RfDetection:
    return RfDetection(name, batch, time_ms, lat, 0.0, signal, 200.0, fingerprint)


def _vectors(detections: list[RfDetection], fixes: list[AisFix]) -> dict[str, dict[str, float]]:
    return build_vectors(correlate_rf(detections, fixes, CONFIG), "b")


def test_group_statistics_match_hand_values() -> None:
    vectors = _vectors(
        [
            _rf("r1", 0, -80.0, "F", 0.0),
            _rf("r2", 2 * _HOUR, -70.0, "F", 0.1, batch="earlier"),
        ],
        [],
    )

    # 只回傳本批次持有者，但群組統計涵蓋其他批次持有的內容列
    assert set(vectors) == {"r1"}
    assert vectors["r1"] == {
        "ais_matched": 0,
        "correlation_confidence": 0.0,
        "detection_count": 2,
        "detections_per_hour": 1.0,
        "fingerprint_similarity": 0.0,
        "has_fingerprint": 1,
        # 0.1 度 = 11119.49 m，歷時 2 小時
        "mean_speed_kn": pytest.approx(11119.49 / 1852 / 2, abs=1e-5),
        "signal_mean_dbm": -75.0,
        "signal_std_db": 5.0,
        "signal_strength_dbm": -80.0,
    }


def test_null_fingerprints_do_not_share_a_group() -> None:
    vectors = _vectors([_rf("r1", 0, -80.0, None, 0.0), _rf("r2", 1, -70.0, None, 0.0)], [])

    for vector in vectors.values():
        assert (vector["detection_count"], vector["has_fingerprint"]) == (1, 0)
        assert (vector["mean_speed_kn"], vector["signal_std_db"]) == (0.0, 0.0)
        assert vector["detections_per_hour"] == 1.0


def test_matched_detection_uses_share_of_matched_vessel_and_rounds() -> None:
    fixes = [
        AisFix(f"a{n}", "b", "999000001", n * _HOUR, 0.0, 0.0, 0.0, 0.0, "cargo")
        for n in range(3)
    ]
    detections = [_rf(f"r{n}", n * _HOUR, -80.0 - n / 3, "F", 0.0) for n in range(3)]

    vector = _vectors(detections, fixes)["r1"]

    assert (vector["ais_matched"], vector["fingerprint_similarity"]) == (1, 1.0)
    assert vector["correlation_confidence"] == 0.925
    assert vector["signal_strength_dbm"] == -80.333333
    assert json.dumps(vector, sort_keys=True)
