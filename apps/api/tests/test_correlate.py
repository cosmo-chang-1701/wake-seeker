import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from api.pipeline.config import DEFAULT_CONFIG_PATH, load_pipeline_config
from api.pipeline.correlate import (
    Components,
    FingerprintHistory,
    confidence_level,
    correlate_rf,
    course_score,
    weighted_confidence,
)
from api.pipeline.enrich import AisFix, RfDetection

CONFIG = load_pipeline_config().correlation
# 赤道上一公尺對應的度數
_METER = 180 / (6_371_000 * 3.141592653589793)


def _fix(
    mmsi: str, time_s: float, north_m: float = 0.0, sog: float = 0.0, cog: float = 0.0
) -> AisFix:
    return AisFix(
        f"a-{mmsi}-{time_s}", "b", mmsi, int(time_s * 1000), north_m * _METER, 0.0, sog, cog, "cargo"
    )


def _rf(
    name: str,
    time_s: float,
    north_m: float = 0.0,
    fingerprint: str | None = None,
    uncertainty: float = 200.0,
) -> RfDetection:
    return RfDetection(
        name, "b", int(time_s * 1000), north_m * _METER, 0.0, -80.0, uncertainty, fingerprint
    )


def test_components_and_weighted_sum_match_hand_values() -> None:
    # 門檻 150 + 1.5 × 200 = 450 m；距離 225 m、時間差 30 秒、無指紋與前次偵測
    result = correlate_rf([_rf("r1", 1000)], [_fix("999000001", 970, 225)], CONFIG)[0]

    assert result.gate_m == 450
    assert result.components is not None and result.match is not None
    assert result.components.spatial == pytest.approx(0.75)
    assert result.components.temporal == pytest.approx(0.75)
    assert (result.components.fingerprint, result.components.course) == (0.5, 0.5)
    # 0.4×0.75 + 0.15×0.75 + 0.3×0.5 + 0.15×0.5
    assert result.confidence == 0.6375
    assert result.level == "medium"
    assert result.match.time_delta_ms == -30_000


def test_dead_reckoning_moves_ais_to_detection_time() -> None:
    # 36 節 = 18.52 m/s，60 秒前進 1111.2 m
    result = correlate_rf(
        [_rf("r1", 60, 1111.2)], [_fix("999000001", 0, 0, sog=36, cog=0)], CONFIG
    )[0]

    assert result.match is not None
    assert result.match.distance_m == pytest.approx(0, abs=0.01)


@pytest.mark.parametrize(
    ("confidence", "level"),
    [(0.8, "high"), (0.799999, "medium"), (0.5, "medium"), (0.499999, "low")],
)
def test_level_boundaries(confidence: float, level: str) -> None:
    assert confidence_level(confidence, CONFIG) == level


def test_weighted_sum_is_rounded_before_grading() -> None:
    assert weighted_confidence(Components(0.8, 0.8, 0.8, 0.8), CONFIG) == 0.8
    assert weighted_confidence(Components(1, 0, 1, 0), CONFIG) == 0.7


@pytest.mark.parametrize(("offset_m", "count"), [(449, 1), (451, 0)])
def test_gate_edge(offset_m: float, count: int) -> None:
    result = correlate_rf([_rf("r1", 0)], [_fix("999000001", 0, offset_m)], CONFIG)[0]

    assert result.candidate_count == count


def test_gate_grows_with_uncertainty() -> None:
    fixes = [_fix("999000001", 0, 700)]

    assert correlate_rf([_rf("r1", 0, uncertainty=200)], fixes, CONFIG)[0].match is None
    assert correlate_rf([_rf("r1", 0, uncertainty=400)], fixes, CONFIG)[0].match is not None


def test_time_window_is_inclusive() -> None:
    for offset, count in ((120, 1), (-120, 1), (120.001, 0), (-120.001, 0)):
        result = correlate_rf([_rf("r1", 1000)], [_fix("999000001", 1000 + offset)], CONFIG)[0]
        assert result.candidate_count == count


def test_one_candidate_per_vessel_and_unmatched_has_no_values() -> None:
    fixes = [_fix("999000001", 0, 100), _fix("999000001", 30, 10), _fix("999000002", 0, 300)]
    matched, unmatched = correlate_rf([_rf("r1", 0), _rf("r2", 5000)], fixes, CONFIG)

    assert matched.candidate_count == 2
    assert matched.match is not None and matched.match.distance_m == pytest.approx(10)
    assert (unmatched.match, unmatched.confidence, unmatched.level) == (None, None, None)
    assert unmatched.gate_m == 450


def test_history_leaves_own_vote_out() -> None:
    fixes = [_fix("999000001", t) for t in (0, 1000)] + [_fix("999000002", 2000)]
    results = correlate_rf(
        [_rf(f"r{n}", n * 1000, fingerprint="F") for n in range(3)], fixes, CONFIG
    )

    assert [r.fingerprint_support for r in results] == [2, 2, 2]
    # r0 看到 {001:1, 002:1}，同票取較小 MMSI；r2 只看到 001
    assert [r.fingerprint_mmsi for r in results] == ["999000001"] * 3
    assert [r.fingerprint_share for r in results] == [0.5, 0.5, 1.0]
    assert results[2].components is not None
    assert results[2].components.fingerprint == 0.0
    assert results[2].fingerprint_similarity == 0.0


def test_insufficient_support_and_neutral_fingerprint() -> None:
    fixes = [_fix("999000001", t) for t in (0, 1000)]
    pair = correlate_rf([_rf(f"r{n}", n * 1000, fingerprint="F") for n in range(2)], fixes, CONFIG)
    alone = correlate_rf([_rf("r0", 0, fingerprint="G")], fixes, CONFIG)[0]

    assert (pair[0].fingerprint_support, pair[0].fingerprint_mmsi) == (1, None)
    assert pair[0].fingerprint_share == 1.0
    assert (alone.fingerprint_support, alone.fingerprint_share) == (0, None)
    assert alone.components is not None and alone.components.fingerprint == 0.5


def test_top_share_below_minimum_is_not_reported() -> None:
    history = FingerprintHistory({"999000002": 1, "999000001": 1, "999000003": 1})

    assert history.top == ("999000001", pytest.approx(1 / 3))
    strict = replace(CONFIG, fingerprint_min_share=0.6)
    fixes = [_fix("999000001", 0), _fix("999000002", 1000), _fix("999000001", 2000)]
    results = correlate_rf(
        [_rf(f"r{n}", n * 1000, fingerprint="F") for n in range(3)], fixes, strict
    )
    assert results[0].fingerprint_mmsi is None


@pytest.mark.parametrize(("cog", "expected"), [(0, 1.0), (90, 0.5), (180, 0.0), (60, 0.75)])
def test_course_score_matches_cosine(cog: float, expected: float) -> None:
    score = course_score(_rf("r2", 600, 1000), _rf("r1", 0), cog, CONFIG)

    assert score == pytest.approx(expected)


def test_course_score_neutral_cases() -> None:
    previous = _rf("r1", 0)

    assert course_score(_rf("r2", 600, 1000), None, 0, CONFIG) == 0.5
    assert course_score(_rf("r2", 3600, 1000), previous, 0, CONFIG) == pytest.approx(1.0)
    assert course_score(_rf("r2", 3601, 1000), previous, 0, CONFIG) == 0.5
    # 位移 399 m 小於兩次不確定度之和 400 m
    assert course_score(_rf("r2", 600, 399), previous, 0, CONFIG) == 0.5


def _toml_value(value: Any) -> str:
    return repr(value) if not isinstance(value, str) else f'"{value}"'


def _write_config(path: Path, document: dict[str, dict[str, Any]]) -> Path:
    lines: list[str] = []
    for section, values in document.items():
        lines.append(f"[{section}]")
        tables = {k: v for k, v in values.items() if isinstance(v, dict)}
        lines += [f"{k} = {_toml_value(v)}" for k, v in values.items() if k not in tables]
        for name, table in tables.items():
            lines.append(f"[{section}.{name}]")
            lines += [f"{k} = {_toml_value(v)}" for k, v in table.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _document() -> dict[str, dict[str, Any]]:
    return tomllib.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))


def test_rewritten_config_loads_identically(tmp_path: Path) -> None:
    path = _write_config(tmp_path / "p.toml", _document())

    assert load_pipeline_config(path) == load_pipeline_config()


@pytest.mark.parametrize("section", ["enrichment", "correlation"])
@pytest.mark.parametrize("change", ["missing", "extra"])
def test_missing_or_extra_key_raises(tmp_path: Path, section: str, change: str) -> None:
    document = _document()
    if change == "missing":
        del document[section][next(iter(document[section]))]
    else:
        document[section]["surprise"] = 1

    with pytest.raises(TypeError):
        load_pipeline_config(_write_config(tmp_path / "p.toml", document))


def test_weights_must_sum_to_one(tmp_path: Path) -> None:
    document = _document()
    document["correlation"]["weight_course"] = 0.16

    with pytest.raises(ValueError, match="權重"):
        load_pipeline_config(_write_config(tmp_path / "p.toml", document))
