import json
from pathlib import Path
from typing import Any

import pytest

from api.db import connect
from api.pipeline.__main__ import main
from api.pipeline.messages import read_batch_file
from api.tests.factories import ais, make_batch, message
from simulator.output import write_batch


@pytest.fixture(scope="module")
def simulated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("simulated")
    write_batch(42, root / "raw", root / "ground_truth")
    return root


@pytest.fixture
def database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    url = f"sqlite:///{tmp_path / 'cli.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    return url


def _batch_id(simulated: Path) -> str:
    return read_batch_file(simulated / "raw" / "seed-42.jsonl").batch_id


def _run_args(simulated: Path, truth: Path | None = None) -> list[str]:
    return [
        "run",
        "--raw-dir",
        str(simulated / "raw"),
        "--ground-truth-dir",
        str(truth or simulated / "ground_truth"),
    ]


def _report_args(simulated: Path, truth: Path | None = None) -> list[str]:
    return [
        "report",
        "--batch-id",
        _batch_id(simulated),
        "--ground-truth-dir",
        str(truth or simulated / "ground_truth"),
    ]


def test_run_prints_stages_and_a_matched_report(
    database_url: str, simulated: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_run_args(simulated)) == 0

    output = capsys.readouterr().out
    for expected in (
        "資料品質報告（合成資料）",
        "landing",
        "normalize",
        "dedupe_validate",
        "enrich_correlate",
        "serve",
        "關聯成功率：",
        "python -m eval.run",
        "耗時",
        "預期",
        "差異 +0",
        "對帳結果：一致（亂數種子 42）",
    ):
        assert expected in output
    assert "不一致項目" not in output


def test_json_stdout_holds_only_the_report(
    database_url: str, simulated: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([*_run_args(simulated), "--seed", "42", "--json"]) == 0

    report: dict[str, Any] = json.loads(capsys.readouterr().out)
    assert set(report) == {
        "batch_id",
        "content_sha256",
        "synthetic",
        "data_mode",
        "rf_available",
        "unavailable_event_types",
        "stale_count",
        "expired_count",
        "sources",
        "total",
        "correlation",
        "reconciliation",
    }
    assert set(report["sources"]) == {"ais", "rf", "heartbeat"}
    assert len(report["total"]) == 10
    assert report["correlation"]["status"] == "available"
    assert set(report["reconciliation"]) == {"status", "seed", "items", "events", "unreadable_files"}
    assert set(report["reconciliation"]["items"][0]) == {
        "source",
        "metric",
        "expected",
        "actual",
        "difference",
        "matched",
        "missing_samples",
        "unexpected_samples",
    }


def test_mismatch_exits_1_and_names_source_and_metric(
    database_url: str,
    simulated: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    truth = json.loads(
        (simulated / "ground_truth" / "seed-42.json").read_text(encoding="utf-8")
    )
    truth["counts"]["heartbeat"]["duplicate"] += 2
    altered = tmp_path / "altered"
    altered.mkdir()
    (altered / "seed-42.json").write_text(json.dumps(truth), encoding="utf-8")

    assert main(_run_args(simulated, altered)) == 1

    listed = capsys.readouterr().out.split("不一致項目：")[1]
    assert "heartbeat 重複 (duplicate)" in listed
    assert "差異 -2" in listed


def test_missing_ground_truth_exits_3(
    database_url: str,
    simulated: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(_run_args(simulated, tmp_path / "absent")) == 3

    assert "找不到對應的對帳檔" in capsys.readouterr().out


def test_broken_ground_truth_is_named_in_both_outputs(
    database_url: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    batch = make_batch(tmp_path, [message("ais", ais(), "2026-01-01T00:00:01.000Z")])
    truth = tmp_path / "truth"
    truth.mkdir()
    (truth / "broken.json").write_text("{broken", encoding="utf-8")
    options = ["--ground-truth-dir", str(truth)]

    assert main(["run", "--file", str(tmp_path / "batch.jsonl"), *options]) == 3
    assert "無法讀取或解析的對帳檔：broken.json" in capsys.readouterr().out

    assert main(["report", "--batch-id", batch.batch_id, *options, "--json"]) == 3
    reconciliation = json.loads(capsys.readouterr().out)["reconciliation"]
    assert reconciliation["status"] == "no_ground_truth"
    assert reconciliation["unreadable_files"] == ["broken.json"]


def test_report_requires_dedupe_after_normalize(
    database_url: str, simulated: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_run_args(simulated)) == 0
    batch_id = _batch_id(simulated)
    capsys.readouterr()

    assert main(["stage", "normalize", "--batch-id", batch_id]) == 0
    reminder = capsys.readouterr().out
    assert reminder.index("stage dedupe_validate") < reminder.index("stage enrich_correlate")
    assert main(_report_args(simulated)) == 2
    assert "dedupe_validate" in capsys.readouterr().err

    assert main(["stage", "dedupe_validate", "--batch-id", batch_id]) == 0
    reminder = capsys.readouterr().out
    assert "stage enrich_correlate" in reminder
    assert "stage dedupe_validate" not in reminder
    assert main(_report_args(simulated)) == 0
    assert "關聯成功率：尚無" in capsys.readouterr().out

    assert main(["stage", "enrich_correlate", "--batch-id", batch_id]) == 0
    assert "stage serve" in capsys.readouterr().out
    assert main(["stage", "serve", "--batch-id", batch_id]) == 0
    assert "提醒" not in capsys.readouterr().out


def test_stage_landing_writes_a_pipeline_run(database_url: str, simulated: Path) -> None:
    assert main(["stage", "landing", "--raw-dir", str(simulated / "raw")]) == 0

    database = connect(database_url)
    try:
        rows = database.fetch_all("SELECT stage, status, batch_id FROM pipeline_runs")
    finally:
        database.close()
    assert rows == [{"stage": "landing", "status": "success", "batch_id": _batch_id(simulated)}]


def test_missing_raw_file_names_the_simulator_command(
    database_url: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", "--seed", "7", "--raw-dir", str(tmp_path)]) == 2
    assert "python -m simulator --seed 7" in capsys.readouterr().err

    assert main(["run", "--file", str(tmp_path / "absent.jsonl")]) == 2


def test_unknown_batch_exits_2(
    database_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["report", "--batch-id", "batch-missing"]) == 2
    assert "找不到批次" in capsys.readouterr().err


def test_unset_database_url_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert main(["report", "--batch-id", "batch-missing"]) == 2
    assert "DATABASE_URL" in capsys.readouterr().err


def test_usage_error_exits_2() -> None:
    with pytest.raises(SystemExit) as raised:
        main(["run", "--seed", "1", "--file", "batch.jsonl"])
    assert raised.value.code == 2


def test_live_batch_report_distinguishes_mode_and_lists_limitations(
    database_url: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    batch = make_batch(
        tmp_path,
        [
            message(
                "ais",
                ais(mmsi="416000001", ais_source="digitraffic", staleness_level="stale"),
                "2026-01-01T00:00:01.000Z",
            ),
            message(
                "ais",
                ais(mmsi="416000002", ais_source="digitraffic", staleness_level="expired"),
                "2026-01-01T00:00:02.000Z",
            ),
        ],
    )
    truth = tmp_path / "absent"
    assert main(["run", "--file", str(tmp_path / "batch.jsonl"), "--ground-truth-dir", str(truth)]) == 3
    run_output = capsys.readouterr().out
    assert "資料品質報告（真實模式・無對帳）" in run_output
    assert "合成資料" not in run_output

    assert main(["report", "--batch-id", batch.batch_id, "--ground-truth-dir", str(truth)]) == 3
    report_output = capsys.readouterr().out
    for expected in (
        "資料品質報告（真實模式・無對帳）",
        "資料模式：live",
        "RF 資料來源：不可用",
        "dark_target",
        "ais_gap",
        "station_degraded",
        "stale 1",
        "expired 1",
    ):
        assert expected in report_output
    assert "合成資料" not in report_output
