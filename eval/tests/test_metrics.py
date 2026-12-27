"""手寫案例驗證比對、彙總與通過判定。"""

from eval.metrics import (
    GapSpan,
    Score,
    SeedResult,
    Thresholds,
    count_found_targets,
    find_failures,
    pool,
    score_gaps,
    score_units,
)

THRESHOLDS = Thresholds(min_precision=0.8, min_recall=0.8)
TRUTH = {"RF-1": "RF-1", "RF-2": "RF-2"}
GAP = GapSpan("999000001", 0, 1000)
PERFECT = Score(10, 0, 0)


def detected(*ids: str) -> list[tuple[str, str]]:
    return [(i, i) for i in ids]


def seed_result(seed: int, dark: Score = PERFECT, untraceable: int = 0) -> SeedResult:
    return SeedResult(
        seed=seed,
        scores={"dark_target": dark, "ais_gap": PERFECT, "implausible_jump": PERFECT},
        dark_targets_injected=1,
        dark_targets_found=1,
        correlation_success_rate=1.0,
        untraceable_events=untraceable,
    )


def test_perfect_result() -> None:
    score = score_units(detected("RF-1", "RF-2"), TRUTH)
    assert (score.tp, score.fp, score.fn) == (2, 0, 0)
    assert (score.precision, score.recall) == (1.0, 1.0)


def test_false_positive_and_false_negative() -> None:
    score = score_units(detected("RF-1", "RF-9"), TRUTH)
    assert (score.tp, score.fp, score.fn) == (1, 1, 1)
    assert score.false_positives == ("RF-9",)
    assert score.false_negatives == ("RF-2",)


def test_duplicate_event_is_false_positive() -> None:
    score = score_units(detected("RF-1", "RF-1", "RF-2"), TRUTH)
    assert (score.tp, score.fp, score.fn) == (2, 1, 0)


def test_dark_target_on_gap_rf_is_false_positive() -> None:
    # 空窗期間的 RF 不在 dark_target 的注入清單內
    score = score_units(detected("RF-1", "RF-2", "RF-GAP"), TRUTH)
    assert score.false_positives == ("RF-GAP",)


def test_gap_match_and_duplicate() -> None:
    assert score_gaps([GAP], [GAP], 0.5) == Score(1, 0, 0)
    duplicated = score_gaps([GapSpan(GAP.mmsi, 0, 900), GAP], [GAP], 0.5)
    assert (duplicated.tp, duplicated.fp, duplicated.fn) == (1, 1, 0)


def test_gap_highest_overlap_is_matched_first() -> None:
    first, second = GapSpan("1", 0, 1000), GapSpan("1", 400, 1400)
    # 事件與 second 重疊最高，不可被清單中較前面的 first 先占用
    score = score_gaps([GapSpan("1", 350, 1350)], [first, second], 0.4)
    assert (score.tp, score.fn) == (1, 1)
    both = score_gaps([GapSpan("1", 350, 1350), GapSpan("1", 0, 1000)], [second, first], 0.4)
    assert (both.tp, both.fp, both.fn) == (2, 0, 0)


def test_gap_pairs_are_chosen_by_overlap_not_list_order() -> None:
    truth = [GapSpan("1", 0, 1000), GapSpan("1", 600, 1600)]
    # 第一個事件與兩個空窗的重疊為 0.43、0.67，第二個事件只能配第一個空窗（0.5）；
    # 依清單順序配對會讓第一個事件占走第一個空窗，只剩一組
    events = [GapSpan("1", 400, 1400), GapSpan("1", 0, 500)]

    score = score_gaps(events, truth, 0.4)

    assert (score.tp, score.fp, score.fn) == (2, 0, 0)


def test_gap_with_too_little_overlap() -> None:
    score = score_gaps([GapSpan(GAP.mmsi, 600, 1600)], [GAP], 0.5)
    assert (score.tp, score.fp, score.fn) == (0, 1, 1)


def test_gap_with_wrong_mmsi() -> None:
    score = score_gaps([GapSpan("999000002", 0, 1000)], [GAP], 0.5)
    assert score.false_positives == ("999000002",)
    assert score.false_negatives == (GAP.mmsi,)


def test_zero_denominators() -> None:
    empty = score_units([], {})
    assert empty.precision is None and empty.recall is None
    failures = find_failures([seed_result(1, dark=empty)], THRESHOLDS)
    assert any("分母為 0" in failure for failure in failures)


def test_pooling_sums_counts() -> None:
    pooled = pool([Score(1, 0, 0), Score(1, 9, 0)])
    # 比值平均會得到 0.55
    assert pooled.precision == 2 / 11


def test_one_seed_missing_dark_threshold_fails() -> None:
    results = [seed_result(1), seed_result(2, dark=Score(7, 0, 3)), seed_result(3)]
    failures = find_failures(results, THRESHOLDS)
    assert failures == ["種子 2 dark_target recall 0.700 < 0.8"]


def test_untraceable_event_fails() -> None:
    assert find_failures([seed_result(1)], THRESHOLDS) == []
    assert find_failures([seed_result(1, untraceable=1)], THRESHOLDS)


def test_no_results_fail() -> None:
    assert find_failures([], THRESHOLDS)


def test_found_targets_need_one_detection() -> None:
    assert count_found_targets([["RF-1", "RF-2"], ["RF-3"]], {"RF-2"}) == 1
