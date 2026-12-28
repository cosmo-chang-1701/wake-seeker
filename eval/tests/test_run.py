"""CLI 結束代碼、JSON 輸出與端到端評估。"""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from api.pipeline.config import load_pipeline_config
from eval import run
from eval.config import load_eval_config
from eval.metrics import EVENT_TYPES, PlacementRecall, Score, SeedResult
from simulator.output import Result, write_batch

SEED = "505"


def stub_result(dark: Score) -> SeedResult:
    perfect = Score(10, 0, 0)
    return SeedResult(
        seed=1,
        scores={
            "dark_target": dark,
            "ais_gap": perfect,
            "implausible_jump": perfect,
            "station_degraded": perfect,
        },
        dark_targets_injected=1,
        dark_targets_found=1,
        correlation_success_rate=None,
        untraceable_events=0,
    )


def test_missed_threshold_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(run, "evaluate_seed", lambda *_: stub_result(Score(1, 0, 9)))
    assert run.main(["--seeds", "1", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["passed"] is False


def test_error_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(*_: object) -> SeedResult:
        raise RuntimeError("故意失敗")

    monkeypatch.setattr(run, "evaluate_seed", broken)
    assert run.main(["--seeds", "1", "--json"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "故意失敗" in captured.err


def test_missing_station_label_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def without_label(seed: int, raw_dir: Path, ground_truth_dir: Path) -> Result:
        written = write_batch(seed, raw_dir, ground_truth_dir)
        document = json.loads(written.ground_truth_path.read_text(encoding="utf-8"))
        del document["injections"]["station_degraded"]
        written.ground_truth_path.write_text(json.dumps(document), encoding="utf-8")
        return written

    monkeypatch.setattr(run, "write_batch", without_label)
    assert run.main(["--seeds", SEED, "--json"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "缺少注入標籤：station_degraded" in captured.err


def test_text_report_labels_placement_table(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counts = {1: PlacementRecall(2, 1), 2: PlacementRecall(3, 4)}

    def labelled(seed: int, *_: object) -> SeedResult:
        return replace(
            stub_result(Score(10, 0, 0)),
            seed=seed,
            dark_target_by_placement={"near_vessel": counts[seed]},
        )

    monkeypatch.setattr(run, "evaluate_seed", labelled)
    assert run.main(["--seeds", "1", "2"]) == 0
    per_seed, pooled = capsys.readouterr().out.split("[彙總]")
    first, second = per_seed.split("[種子 2]")
    header = (
        "  dark_target 各放置類別的 recall（僅供參考，不影響通過判定）\n"
        "  placement            TP   FN   recall\n"
    )
    assert header + "  near_vessel           2    1    0.667\n" in first
    assert header + "  near_vessel           3    4    0.429\n" in second
    # 先加總筆數再取比值：5 / 10
    assert header + "  near_vessel           5    5    0.500\n" in pooled


def test_ground_truth_without_placement_is_still_scored(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def without_placement(seed: int, raw_dir: Path, ground_truth_dir: Path) -> Result:
        written = write_batch(seed, raw_dir, ground_truth_dir)
        document = json.loads(written.ground_truth_path.read_text(encoding="utf-8"))
        for target in document["injections"]["dark_target"]:
            del target["placement"]
        written.ground_truth_path.write_text(json.dumps(document), encoding="utf-8")
        return written

    assert run.main(["--seeds", SEED, "--json"]) == 0
    labelled = json.loads(capsys.readouterr().out)
    monkeypatch.setattr(run, "write_batch", without_placement)
    assert run.main(["--seeds", SEED, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["dark_target_by_placement"] == {}
    assert report["seeds"][0]["dark_target_by_placement"] == {}
    assert report["pooled"] == labelled["pooled"]
    assert run.main(["--seeds", SEED]) == 0
    assert "尚無（對帳檔沒有放置類別）" in capsys.readouterr().out


def test_duplicate_seeds_exit_2() -> None:
    assert run.main(["--seeds", "1", "1"]) == 2


def test_unwritable_output_exits_2(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(run, "evaluate_seed", lambda *_: stub_result(Score(1, 0, 0)))
    target = tmp_path / "missing" / "report.json"
    assert run.main(["--seeds", "1", "--output", str(target)]) == 2
    assert capsys.readouterr().out == ""


def test_end_to_end_is_repeatable(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    # 指向不可用的網址：若評估誤用 DATABASE_URL，執行即失敗
    monkeypatch.setenv("DATABASE_URL", "invalid://unused")
    outputs = []
    for name in ("first.json", "second.json"):
        path = tmp_path / name
        assert run.main(["--seeds", SEED, "101", "--json", "--output", str(path)]) == 0
        printed = capsys.readouterr().out
        assert path.read_text(encoding="utf-8") == printed
        outputs.append(printed)
    assert outputs[0] == outputs[1]
    report = json.loads(outputs[0])
    assert set(report) == {
        "synthetic",
        "thresholds",
        "model",
        "seeds",
        "pooled",
        "dark_target_by_placement",
        "passed",
    }
    pooled = report["dark_target_by_placement"]
    assert set(pooled) == {"remote", "lane", "near_vessel"}
    for name, item in pooled.items():
        assert set(item) == {"tp", "fn", "recall"}
        for key in ("tp", "fn"):
            assert item[key] == sum(
                e["dark_target_by_placement"][name][key] for e in report["seeds"]
            )
    # 分項必須加總回 dark_target 的總數
    for entry in [*report["seeds"], {"dark_target": report["pooled"]["dark_target"], **report}]:
        for key in ("tp", "fn"):
            total = sum(item[key] for item in entry["dark_target_by_placement"].values())
            assert total == entry["dark_target"][key]
    assert report["synthetic"] is True and report["passed"] is True
    assert [entry["seed"] for entry in report["seeds"]] == [int(SEED), 101]


def test_broken_pipeline_config_fails(capsys: pytest.CaptureFixture[str]) -> None:
    """負向對照：刻意弄壞門檻時評估必須抓得出來。"""
    config = load_pipeline_config()
    broken = replace(
        config,
        events=replace(
            config.events, dark_signal_threshold_dbm=-50.0, station_min_heartbeats=1000
        ),
        enrichment=replace(
            config.enrichment, ais_gap_threshold_s=3 * 3600, jump_speed_factor=10.0
        ),
    )
    arguments = ["--seeds", SEED, "--json"]
    run.main(arguments, pipeline_config=config, eval_config=load_eval_config())
    baseline = json.loads(capsys.readouterr().out)
    assert run.main(arguments, pipeline_config=broken) == 1
    degraded = json.loads(capsys.readouterr().out)
    assert degraded["passed"] is False
    for name in EVENT_TYPES:
        assert degraded["pooled"][name]["recall"] < baseline["pooled"][name]["recall"]


def test_broken_station_threshold_alone_fails(capsys: pytest.CaptureFixture[str]) -> None:
    """只弄壞站台門檻：其他類型照常達標時，評估仍須失敗。"""
    config = load_pipeline_config()
    broken = replace(config, events=replace(config.events, station_min_heartbeats=1000))

    assert run.main(["--seeds", SEED, "--json"], pipeline_config=broken) == 1

    pooled = json.loads(capsys.readouterr().out)["pooled"]
    assert pooled["station_degraded"]["recall"] == 0
    for name in EVENT_TYPES:
        if name != "station_degraded":
            assert pooled[name]["recall"] >= load_eval_config().min_recall
