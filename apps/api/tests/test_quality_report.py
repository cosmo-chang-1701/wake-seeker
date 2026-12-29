import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from api.db import Database
from api.pipeline import runner
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch, RawMessage
from api.pipeline.quality import METRICS, AppliedCorrection, measure_batch
from api.pipeline.queries import StagePrerequisiteError
from api.pipeline.reconcile import build_report
from api.pipeline.runner import run_landing, run_pipeline, run_single_stage
from api.tests.factories import ais, heartbeat, make_batch, message, rf

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T00:00:05.000Z"
_LATE = "2026-01-01T00:20:00.000Z"
_LATER = "2026-01-01T00:30:00.000Z"


def _ais(mmsi: str, received_at: str = _RECEIVED, **overrides: object) -> RawMessage:
    return message("ais", ais(mmsi=mmsi, station_id="ST-2", **overrides), received_at)


def _messages() -> list[RawMessage]:
    """每種異常各有已知數量；ST-1 時鐘偏移 90 秒，ST-2 無偏移。"""
    return [
        message("heartbeat", heartbeat(clock_offset_ms=90_000), _RECEIVED),
        message("heartbeat", heartbeat(station_id="ST-2"), _RECEIVED),
        _ais("999000001"),
        # 只有後到的副本超過補傳門檻，不應計為補傳
        _ais("999000001", _LATE),
        # 同時重複且缺值
        _ais("999000002", sog=None),
        _ais("999000002", sog=None),
        _ais("999000003", lat=10.1234567),
        _ais("999000004", _LATE),
        _ais("999000004", _LATER),
        _ais("999000004", _LATER),
        message("rf", rf(timestamp="2026-01-01T00:01:30Z"), _RECEIVED),
    ]


_EXPECTED = {
    "ais": (8, 4, 4, 1, 1, 1, 0, 1, 3),
    "rf": (1, 1, 0, 0, 0, 0, 1, 0, 1),
    "heartbeat": (2, 2, 0, 0, 0, 0, 1, 0, 2),
}
_METRIC_NAMES = (
    "received",
    "unique",
    "duplicate",
    "late_arrival",
    "missing_value",
    "quarantined",
    "time_corrected",
    "format_normalized",
    "valid",
)


def _expected_sources() -> dict[str, dict[str, object]]:
    return {
        source: {**dict(zip(_METRIC_NAMES, values, strict=True)), "balanced": True}
        for source, values in _EXPECTED.items()
    }


def _load(database: Database, tmp_path: Path, name: str = "batch.jsonl") -> RawBatch:
    batch = make_batch(tmp_path, _messages(), name)
    run_pipeline(database, batch, CONFIG)
    return batch


def _hash(mmsi: str, **overrides: object) -> str:
    return hashlib.sha256(_ais(mmsi, **overrides).payload.encode("utf-8")).hexdigest()


def test_hand_written_batch_gives_expected_counts(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path)

    quality = measure_batch(database, batch.batch_id)
    report = quality.to_report()

    assert report["sources"] == _expected_sources()
    assert report["total"]["received"] == 11
    assert report["total"]["duplicate"] == 4
    assert report["total"]["balanced"] is True
    assert report["synthetic"] is True
    assert report["content_sha256"] == batch.content_sha256
    assert report["correlation"] == {
        "status": "available",
        "success_rate": 1.0,
        "evaluated": 1,
        "matched": 1,
        "unmatched": 0,
        "levels": {"high": 0, "medium": 1, "low": 0},
        "events": {
            "ais_gap": 0,
            "dark_target": 0,
            "implausible_jump": 0,
            "station_degraded": 0,
        },
        "reason": None,
    }
    members = quality.sources["ais"].members
    assert members["duplicate"] == Counter(
        {_hash("999000001"): 1, _hash("999000002", sog=None): 1, _hash("999000004"): 2}
    )
    assert members["missing_value"] == Counter([_hash("999000002", sog=None)])
    assert members["late_arrival"] == Counter([_hash("999000004")])
    # 只有 ST-1 的訊息被校正，且帶有實際套用的偏移量
    for source in ("rf", "heartbeat"):
        corrections = quality.sources[source].corrections
        assert list(corrections.values()) == [AppliedCorrection("ST-1", 90_000)]
        assert Counter(corrections.keys()) == quality.sources[source].members["time_corrected"]
    assert quality.sources["ais"].corrections == {}


def test_counts_describe_the_batch_file_even_when_keys_belong_to_another_batch(
    database: Database, tmp_path: Path
) -> None:
    _load(database, tmp_path)
    # 多一筆訊息使檔案雜湊不同，其餘鍵全由第一批持有
    second = make_batch(tmp_path, [*_messages(), _ais("999000009")], "second.jsonl")
    run_pipeline(database, second, CONFIG)

    sources = measure_batch(database, second.batch_id).to_report()["sources"]

    expected = _expected_sources()
    expected["ais"] |= {"received": 9, "unique": 5, "valid": 4}
    assert sources == expected


def test_lost_typed_row_makes_the_source_unbalanced(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path)
    database.execute("DELETE FROM rf_detections")

    report = measure_batch(database, batch.batch_id).to_report()

    assert report["sources"]["rf"]["valid"] == 0
    assert report["sources"]["rf"]["balanced"] is False
    assert report["total"]["balanced"] is False


def test_unbalanced_source_makes_reconciliation_mismatched(
    database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path)
    quality = measure_batch(database, batch.batch_id)
    # 以刪除前的量測值組出對帳檔，使逐項比對全數相符，只剩收支不平衡
    truth = {
        "seed": 0,
        "raw_sha256": batch.content_sha256,
        "counts": {name: source.counts for name, source in quality.sources.items()},
        "members": {
            name: {
                metric: dict(source.members[metric])
                if metric == "duplicate"
                else list(source.members[metric].elements())
                for metric in METRICS
                if metric != "received"
            }
            for name, source in quality.sources.items()
        },
        "injections": {"ais_gap": [], "dark_target": [], "implausible_jump": []},
    }
    directory = tmp_path / "truth"
    directory.mkdir()
    (directory / "truth.json").write_text(json.dumps(truth), encoding="utf-8")
    assert build_report(database, batch.batch_id, directory)["reconciliation"]["status"] == (
        "matched"
    )

    database.execute("DELETE FROM rf_detections")
    reconciliation = build_report(database, batch.batch_id, directory)["reconciliation"]

    assert all(item["matched"] for item in reconciliation["items"])
    assert reconciliation["status"] == "mismatched"


def test_unknown_batch_is_rejected(database: Database) -> None:
    with pytest.raises(LookupError, match="找不到批次"):
        measure_batch(database, "batch-missing")


def test_landed_only_batch_is_rejected(database: Database, tmp_path: Path) -> None:
    batch = make_batch(tmp_path, _messages())
    run_landing(database, batch)

    with pytest.raises(StagePrerequisiteError, match="normalize"):
        measure_batch(database, batch.batch_id)


@pytest.mark.parametrize(
    ("stage", "function"),
    [("normalize", "normalize_batch"), ("dedupe_validate", "dedupe_and_validate_batch")],
)
def test_failed_latest_stage_run_is_rejected(
    database: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
    function: str,
) -> None:
    batch = _load(database, tmp_path)

    def fail(*args: object) -> None:
        raise RuntimeError("模擬失敗")

    monkeypatch.setattr(runner, function, fail)
    with pytest.raises(RuntimeError, match="模擬失敗"):
        run_single_stage(database, stage, batch.batch_id, CONFIG)

    with pytest.raises(RuntimeError, match=f"{stage} 階段失敗"):
        measure_batch(database, batch.batch_id)


def test_normalize_rerun_requires_dedupe_rerun(database: Database, tmp_path: Path) -> None:
    batch = _load(database, tmp_path)
    before = measure_batch(database, batch.batch_id)

    run_single_stage(database, "normalize", batch.batch_id, CONFIG)
    with pytest.raises(RuntimeError, match="重跑 dedupe_validate"):
        measure_batch(database, batch.batch_id)

    run_single_stage(database, "dedupe_validate", batch.batch_id, CONFIG)
    after = measure_batch(database, batch.batch_id)
    assert after.sources == before.sources
    assert before.correlation["status"] == "available"
    correlation = after.to_report()["correlation"]
    assert correlation["status"] == "not_available"
    assert correlation["success_rate"] is None
    assert "enrich_correlate" in correlation["reason"]
