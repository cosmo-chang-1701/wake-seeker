import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch, read_batch_file
from api.pipeline.quality import METRICS, measure_batch
from api.pipeline.reconcile import GroundTruthError, build_report
from api.pipeline.runner import run_pipeline
from api.tests.factories import heartbeat, make_batch, message, rf
from simulator.output import write_batch

CONFIG = load_pipeline_config()
_SEEDS = (1, 7, 42, 100, 2026)
# 種子 42 的（注入, 偵測）筆數：實測值，偵測規則或模擬器的改動須是刻意的
_SEED_42_EVENTS = {
    "ais_gap": (3, 3),
    "dark_target": (32, 29),
    "implausible_jump": (3, 3),
    "station_degraded": (3, 3),
}


@pytest.fixture(scope="module")
def simulated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """所有種子的模擬器實際輸出，整個模組只產生一次。"""
    root = tmp_path_factory.mktemp("simulated")
    for seed in _SEEDS:
        write_batch(seed, root / "raw", root / "ground_truth")
    return root


def _load(database: Database, simulated: Path, seed: int) -> RawBatch:
    batch = read_batch_file(simulated / "raw" / f"seed-{seed}.jsonl")
    run_pipeline(database, batch, CONFIG)
    return batch


@pytest.fixture(scope="module")
def loaded(module_database: Database, simulated: Path) -> tuple[Database, RawBatch]:
    """種子 42 只匯入一次；僅限不改動資料庫的測試使用。"""
    return module_database, _load(module_database, simulated, 42)


def _skip_on_postgresql(database: Database, reason: str) -> None:
    """整批匯入在 PostgreSQL 上耗時（CI 約 14 秒），只保留能暴露方言差異的案例。"""
    if database.dialect == "postgresql":
        pytest.skip(reason)


def _assert_matched(report: dict[str, Any], seed: int) -> None:
    reconciliation = report["reconciliation"]
    assert [item for item in reconciliation["items"] if not item["matched"]] == []
    assert len(reconciliation["items"]) == 24
    assert all(entry["balanced"] for entry in report["sources"].values())
    assert reconciliation["status"] == "matched"
    assert reconciliation["seed"] == seed


def _altered_truth(
    simulated: Path, directory: Path, seed: int
) -> tuple[dict[str, Any], Path]:
    """讀出對帳檔供測試竄改；回傳內容與複本應寫入的路徑。"""
    original = simulated / "ground_truth" / f"seed-{seed}.json"
    directory.mkdir()
    return json.loads(original.read_text(encoding="utf-8")), directory / original.name


def _mismatches(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in report["reconciliation"]["items"] if not item["matched"]]


def _assert_simulator_batch_reconciles(
    database: Database, batch: RawBatch, simulated: Path, seed: int
) -> None:
    report = build_report(database, batch.batch_id, simulated / "ground_truth")

    _assert_matched(report, seed)
    for metric in (
        "duplicate",
        "late_arrival",
        "missing_value",
        "time_corrected",
        "format_normalized",
    ):
        assert report["total"][metric] > 0
    events = {entry["injection"]: entry for entry in report["reconciliation"]["events"]}
    assert set(events) == {"ais_gap", "dark_target", "implausible_jump", "station_degraded"}
    truth_path = simulated / "ground_truth" / f"seed-{seed}.json"
    injections = json.loads(truth_path.read_text(encoding="utf-8"))["injections"]
    for name, entry in events.items():
        # 預期值直接取自對帳檔與事件表，不沿用報告自身的計算結果
        injected = (
            sum(len(target["rf_event_ids"]) for target in injections[name])
            if name == "dark_target"
            else len(injections[name])
        )
        (row,) = database.fetch_all(
            "SELECT COUNT(*) AS total FROM events WHERE is_current = 1 AND event_type = ?",
            (name,),
        )
        assert injected > 0
        assert row["total"] > 0
        assert (entry["injected"], entry["detected"]) == (injected, row["total"])
        assert entry["difference"] == row["total"] - injected


def test_default_seed_reconciles(loaded: tuple[Database, RawBatch], simulated: Path) -> None:
    # 兩種方言都要驗證；沿用 loaded 的匯入結果，省去在 PostgreSQL 上再匯入一次
    database, batch = loaded

    _assert_simulator_batch_reconciles(database, batch, simulated, 42)
    report = build_report(database, batch.batch_id, simulated / "ground_truth")
    assert {
        entry["injection"]: (entry["injected"], entry["detected"])
        for entry in report["reconciliation"]["events"]
    } == _SEED_42_EVENTS


@pytest.mark.parametrize("seed", [seed for seed in _SEEDS if seed != 42])
def test_simulator_output_reconciles(database: Database, simulated: Path, seed: int) -> None:
    _skip_on_postgresql(database, "其他種子只差在資料內容，由 SQLite 驗證")
    batch = _load(database, simulated, seed)

    _assert_simulator_batch_reconciles(database, batch, simulated, seed)


def test_running_the_same_batch_twice_gives_an_identical_report(
    database: Database, simulated: Path
) -> None:
    _skip_on_postgresql(database, "PostgreSQL 的冪等性由 test_runner 以小批次驗證")
    truth = simulated / "ground_truth"
    batch = _load(database, simulated, 42)
    first = build_report(database, batch.batch_id, truth)

    _load(database, simulated, 42)

    assert build_report(database, batch.batch_id, truth) == first


@pytest.mark.parametrize("order", [(42, 7), (7, 42)])
def test_two_seeds_in_one_database_both_match(
    database: Database, simulated: Path, order: tuple[int, int]
) -> None:
    if order != (42, 7):
        _skip_on_postgresql(database, "匯入順序的影響與方言無關，由 SQLite 驗證")
    batches = {seed: _load(database, simulated, seed) for seed in order}

    for seed, batch in batches.items():
        report = build_report(database, batch.batch_id, simulated / "ground_truth")
        _assert_matched(report, seed)


def test_counts_do_not_depend_on_ground_truth(
    loaded: tuple[Database, RawBatch], simulated: Path, tmp_path: Path
) -> None:
    database, batch = loaded

    with_truth = build_report(database, batch.batch_id, simulated / "ground_truth")
    without = build_report(database, batch.batch_id, tmp_path / "absent")

    assert without["reconciliation"] == {
        "status": "no_ground_truth",
        "seed": None,
        "items": [],
        "events": [],
        "unreadable_files": [],
    }
    for key in ("sources", "total", "correlation"):
        assert without[key] == with_truth[key]


def test_unreadable_files_are_listed_only_without_a_match(
    loaded: tuple[Database, RawBatch], simulated: Path, tmp_path: Path
) -> None:
    database, batch = loaded
    truth, path = _altered_truth(simulated, tmp_path / "altered", 42)
    (path.parent / "b.json").write_bytes(b"\xff")
    (path.parent / "a.json").write_text("{broken", encoding="utf-8")
    (path.parent / "other.json").write_text("[]", encoding="utf-8")

    without = build_report(database, batch.batch_id, path.parent)
    path.write_text(json.dumps(truth), encoding="utf-8")
    matched = build_report(database, batch.batch_id, path.parent)

    assert without["reconciliation"]["status"] == "no_ground_truth"
    assert without["reconciliation"]["unreadable_files"] == ["a.json", "b.json"]
    assert matched["reconciliation"]["status"] == "matched"
    assert matched["reconciliation"]["unreadable_files"] == []


def test_changed_count_is_reported(
    loaded: tuple[Database, RawBatch], simulated: Path, tmp_path: Path
) -> None:
    database, batch = loaded
    truth, path = _altered_truth(simulated, tmp_path / "altered", 42)
    truth["counts"]["rf"]["received"] += 1
    path.write_text(json.dumps(truth), encoding="utf-8")

    report = build_report(database, batch.batch_id, path.parent)

    assert report["reconciliation"]["status"] == "mismatched"
    (item,) = _mismatches(report)
    assert (item["source"], item["metric"], item["difference"]) == ("rf", "received", -1)


@pytest.mark.parametrize(
    ("field", "value"), [("offset_ms", 60_000), ("station_id", "ST-unknown")]
)
def test_wrong_clock_offset_is_reported_although_counts_agree(
    loaded: tuple[Database, RawBatch],
    simulated: Path,
    tmp_path: Path,
    field: str,
    value: int | str,
) -> None:
    database, batch = loaded
    truth, path = _altered_truth(simulated, tmp_path / "altered", 42)
    (injection,) = truth["injections"]["clock_offset"]
    assert injection[field] != value
    injection[field] = value
    path.write_text(json.dumps(truth), encoding="utf-8")

    report = build_report(database, batch.batch_id, path.parent)

    assert report["reconciliation"]["status"] == "mismatched"
    items = _mismatches(report)
    assert {(item["source"], item["metric"]) for item in items} == {
        (source, "time_corrected")
        for source, members in truth["members"].items()
        if members["time_corrected"]
    }
    assert items
    for item in items:
        expected = sorted(truth["members"][item["source"]]["time_corrected"])[:10]
        assert item["difference"] == 0
        assert item["missing_samples"] == expected
        assert item["unexpected_samples"] == expected


def test_ground_truth_without_clock_offsets_still_reconciles(
    loaded: tuple[Database, RawBatch], simulated: Path, tmp_path: Path
) -> None:
    database, batch = loaded
    truth, path = _altered_truth(simulated, tmp_path / "altered", 42)
    del truth["injections"]["clock_offset"]
    path.write_text(json.dumps(truth), encoding="utf-8")

    report = build_report(database, batch.batch_id, path.parent)

    _assert_matched(report, 42)


@pytest.mark.parametrize("metric", ["late_arrival", "duplicate"])
def test_swapped_member_is_reported_with_samples(
    loaded: tuple[Database, RawBatch], simulated: Path, tmp_path: Path, metric: str
) -> None:
    database, batch = loaded
    truth, path = _altered_truth(simulated, tmp_path / "altered", 42)
    members = truth["members"]["ais"][metric]
    fake = "0" * 64
    if metric == "duplicate":
        removed = sorted(members)[0]
        members[fake] = members.pop(removed)
    else:
        removed = members[0]
        members[0] = fake
    path.write_text(json.dumps(truth), encoding="utf-8")

    report = build_report(database, batch.batch_id, path.parent)

    assert report["reconciliation"]["status"] == "mismatched"
    (item,) = _mismatches(report)
    assert (item["source"], item["metric"], item["difference"]) == ("ais", metric, 0)
    assert item["missing_samples"] == [fake]
    assert item["unexpected_samples"] == [removed]


def test_unbalanced_source_is_not_matched(database: Database, simulated: Path) -> None:
    _skip_on_postgresql(database, "收支不平衡由 test_quality_report 的小批次在兩種方言驗證")
    batch = _load(database, simulated, 42)
    database.execute("DELETE FROM rf_detections")

    report = build_report(database, batch.batch_id, simulated / "ground_truth")

    assert _mismatches(report) == []
    assert report["reconciliation"]["status"] == "mismatched"


def test_malformed_matching_ground_truth_raises(
    loaded: tuple[Database, RawBatch], simulated: Path, tmp_path: Path
) -> None:
    database, batch = loaded
    truth, path = _altered_truth(simulated, tmp_path / "altered", 42)
    del truth["counts"]
    path.write_text(json.dumps(truth), encoding="utf-8")

    with pytest.raises(ValueError, match="對帳檔結構不符"):
        build_report(database, batch.batch_id, path.parent)


@pytest.mark.parametrize(
    "clock_offset", [None, [{"station_id": "ST-03"}]], ids=["null", "entry_without_offset"]
)
def test_malformed_clock_offset_raises(
    loaded: tuple[Database, RawBatch],
    simulated: Path,
    tmp_path: Path,
    clock_offset: list[dict[str, str]] | None,
) -> None:
    database, batch = loaded
    truth, path = _altered_truth(simulated, tmp_path / "altered", 42)
    truth["injections"]["clock_offset"] = clock_offset
    path.write_text(json.dumps(truth), encoding="utf-8")

    with pytest.raises(ValueError, match="對帳檔結構不符"):
        build_report(database, batch.batch_id, path.parent)


def test_only_the_station_with_a_wrong_offset_is_listed(
    database: Database, tmp_path: Path
) -> None:
    offsets = {"ST-1": 90_000, "ST-2": 30_000}
    received_at = "2026-01-01T00:05:00.000Z"
    detections = {
        station: message("rf", rf(event_id=f"RF-{station}", station_id=station), received_at)
        for station in offsets
    }
    heartbeats = [
        message("heartbeat", heartbeat(station_id=station, clock_offset_ms=offset), received_at)
        for station, offset in offsets.items()
    ]
    batch = make_batch(tmp_path, [*heartbeats, *detections.values()])
    run_pipeline(database, batch, CONFIG)
    quality = measure_batch(database, batch.batch_id)
    assert quality.sources["rf"].members["time_corrected"].total() == 2
    # 除注入偏移量外直接取量測值，使唯一的差異來源是偏移量比對
    truth: dict[str, Any] = {
        "seed": 0,
        "raw_sha256": batch.content_sha256,
        "counts": {name: source.counts for name, source in quality.sources.items()},
        "members": {
            name: {
                metric: dict(source.members[metric])
                if metric == "duplicate"
                else list(source.members[metric])
                for metric in METRICS
                if metric != "received"
            }
            for name, source in quality.sources.items()
        },
        "injections": {
            "ais_gap": [],
            "dark_target": [],
            "implausible_jump": [],
            "clock_offset": [
                {"station_id": "ST-1", "offset_ms": offsets["ST-1"]},
                {"station_id": "ST-2", "offset_ms": 60_000},
            ],
        },
    }
    directory = tmp_path / "truth"
    directory.mkdir()
    (directory / "truth.json").write_text(json.dumps(truth), encoding="utf-8")

    report = build_report(database, batch.batch_id, directory)

    assert report["reconciliation"]["status"] == "mismatched"
    items = _mismatches(report)
    assert {(item["source"], item["metric"]) for item in items} == {
        ("rf", "time_corrected"),
        ("heartbeat", "time_corrected"),
    }
    wrong = {
        "rf": detections["ST-2"],
        "heartbeat": heartbeats[1],
    }
    for item in items:
        expected = [hashlib.sha256(wrong[item["source"]].payload.encode("utf-8")).hexdigest()]
        assert item["difference"] == 0
        assert item["missing_samples"] == expected
        assert item["unexpected_samples"] == expected


def test_station_outages_are_all_detected(
    loaded: tuple[Database, RawBatch], simulated: Path
) -> None:
    database, batch = loaded

    report = build_report(database, batch.batch_id, simulated / "ground_truth")

    events = {entry["injection"]: entry for entry in report["reconciliation"]["events"]}
    assert (events["station_degraded"]["injected"], events["station_degraded"]["detected"]) == (
        3,
        3,
    )


def test_ground_truth_without_station_labels_still_reconciles(
    loaded: tuple[Database, RawBatch], simulated: Path, tmp_path: Path
) -> None:
    database, batch = loaded
    truth, path = _altered_truth(simulated, tmp_path / "altered", 42)
    del truth["injections"]["station_degraded"]
    path.write_text(json.dumps(truth), encoding="utf-8")

    reconciliation = build_report(database, batch.batch_id, path.parent)["reconciliation"]

    assert reconciliation["status"] == "matched"
    assert {entry["injection"] for entry in reconciliation["events"]} == {
        "ais_gap",
        "dark_target",
        "implausible_jump",
    }


@pytest.mark.parametrize("event_type", ["ais_gap", "dark_target", "implausible_jump"])
def test_ground_truth_missing_other_labels_raises(
    loaded: tuple[Database, RawBatch], simulated: Path, tmp_path: Path, event_type: str
) -> None:
    database, batch = loaded
    truth, path = _altered_truth(simulated, tmp_path / "altered", 42)
    del truth["injections"][event_type]
    path.write_text(json.dumps(truth), encoding="utf-8")

    with pytest.raises(ValueError, match=event_type):
        build_report(database, batch.batch_id, path.parent)


@pytest.mark.parametrize(
    ("path_to_value", "value", "field"),
    [
        (("seed",), "9876543", "seed"),
        (("seed",), True, "seed"),
        (("counts", "rf"), [], "counts.rf"),
        (("counts", "ais", "received"), "9876543", "counts.ais.received"),
        (("members", "ais", "late_arrival"), "9876543", "members.ais.late_arrival"),
        (("members", "ais", "late_arrival"), [9876543], "members.ais.late_arrival"),
        (("members", "ais", "duplicate"), {"9876543": "x"}, "members.ais.duplicate"),
        (("injections", "ais_gap"), {"9876543": 1}, "injections.ais_gap"),
        (("injections", "implausible_jump"), ["9876543"], "injections.implausible_jump[0]"),
        (
            ("injections", "dark_target"),
            [{"rf_event_ids": "9876543"}],
            "injections.dark_target[0].rf_event_ids",
        ),
        (("injections", "station_degraded"), None, "injections.station_degraded"),
        (
            ("injections", "clock_offset"),
            [{"station_id": "ST-02", "offset_ms": "9876543"}],
            "injections.clock_offset[0].offset_ms",
        ),
    ],
)
def test_wrong_value_type_names_the_field_only(
    loaded: tuple[Database, RawBatch],
    simulated: Path,
    tmp_path: Path,
    path_to_value: tuple[str, ...],
    value: object,
    field: str,
) -> None:
    database, batch = loaded
    truth, path = _altered_truth(simulated, tmp_path / "altered", 42)
    parent = truth
    for key in path_to_value[:-1]:
        parent = parent[key]
    parent[path_to_value[-1]] = value
    path.write_text(json.dumps(truth), encoding="utf-8")

    with pytest.raises(GroundTruthError) as raised:
        build_report(database, batch.batch_id, path.parent)

    assert str(raised.value) == f"對帳檔結構不符，欄位缺少或型別錯誤：{field}"
