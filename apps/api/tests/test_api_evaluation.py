"""批次評估報告端點。"""

import json
from pathlib import Path
from typing import Any, Literal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch, RawMessage
from api.pipeline.runner import run_landing, run_pipeline, run_single_stage
from api.routes.quality import get_ground_truth_dir
from api.tests.factories import ais, make_batch, message, rf
from eval.config import load_eval_config

CONFIG = load_pipeline_config()
Stage = Literal["normalize", "dedupe_validate", "enrich_correlate", "serve"]
_URL = "/api/evaluation/report"
_RECEIVED = "2026-01-01T00:00:05.000Z"
_GAP = {
    "mmsi": "999000001",
    "last_ais_before": "2026-01-01T00:00:00Z",
    "first_ais_after": "2026-01-01T00:31:00Z",
}


def _ais(timestamp: str, **overrides: Any) -> RawMessage:
    return message("ais", ais(timestamp=timestamp, **overrides), _RECEIVED)


def _rf(event_id: str, timestamp: str) -> RawMessage:
    payload = rf(event_id=event_id, timestamp=timestamp, signal_strength_dbm=-70.0)
    return message("rf", payload, _RECEIVED)


def _gap_and_dark() -> list[RawMessage]:
    """一次中斷（附 RF 佐證）與一個暗目標。"""
    return [
        _ais("2026-01-01T00:00:00Z"),
        _ais("2026-01-01T00:31:00Z"),
        _rf("RF-GAP", "2026-01-01T00:15:00Z"),
        _rf("RF-DARK", "2026-01-01T05:00:00Z"),
    ]


def _jump() -> list[RawMessage]:
    other = {"mmsi": "999000002", "sog": 0.0}
    return [
        _ais("2026-01-01T02:00:00Z", lat=12.0, **other),
        _ais("2026-01-01T02:01:00Z", lat=13.0, **other),
        _ais("2026-01-01T02:02:00Z", lat=12.0, **other),
    ]


def _load(
    database: Database, tmp_path: Path, messages: list[RawMessage], name: str = "a.jsonl"
) -> RawBatch:
    batch = make_batch(tmp_path, messages, name)
    run_pipeline(database, batch, CONFIG)
    return batch


@pytest.fixture
def truth_dir(client: TestClient, tmp_path: Path) -> Path:
    directory = tmp_path / "truth"
    directory.mkdir()
    app = client.app
    assert isinstance(app, FastAPI)
    app.dependency_overrides[get_ground_truth_dir] = lambda: directory
    return directory


def _write_truth(
    directory: Path,
    batch: RawBatch,
    *,
    dark: tuple[str, ...] = (),
    gaps: tuple[dict[str, str], ...] = (),
    jumps: tuple[dict[str, str], ...] = (),
    seed: int = 7,
) -> None:
    document = {
        "seed": seed,
        "raw_sha256": batch.content_sha256,
        "injections": {
            "dark_target": [{"rf_event_ids": [event_id]} for event_id in dark],
            "ais_gap": list(gaps),
            "implausible_jump": list(jumps),
        },
    }
    path = directory / f"{batch.batch_id}.json"
    path.write_text(json.dumps(document), encoding="utf-8")


def _content_hash(database: Database, batch: RawBatch, line: int) -> str:
    rows = database.fetch_all(
        "SELECT content_hash FROM raw_messages WHERE raw_id = ?",
        (f"{batch.batch_id}:{line:06d}",),
    )
    return str(rows[0]["content_hash"])


def _report(client: TestClient, batch: RawBatch) -> dict[str, Any]:
    response = client.get(_URL, params={"batch_id": batch.batch_id})
    assert response.status_code == 200, response.text
    return dict(response.json())


def _score(
    event_type: str,
    counts: tuple[int, int, int],
    precision: float | None,
    recall: float | None,
    passed: bool,
) -> dict[str, Any]:
    tp, fp, fn = counts
    return {
        "event_type": event_type,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "passed": passed,
    }


def test_scores_match_hand_computed_values(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    batch = _load(database, tmp_path, [*_gap_and_dark(), *_jump()])
    # 跳變事件錨定在第二筆跳變軌跡點，即本批次第 6 行
    jumped = _content_hash(database, batch, 6)
    _write_truth(
        truth_dir,
        batch,
        dark=("RF-DARK", "RF-ABSENT"),
        gaps=(_GAP,),
        jumps=({"content_hash": jumped, "mmsi": "999000002"},),
    )
    config = load_eval_config()

    assert _report(client, batch) == {
        "synthetic": True,
        "batch_id": batch.batch_id,
        "status": "available",
        "seed": 7,
        "thresholds": {
            "min_precision": config.min_precision,
            "min_recall": config.min_recall,
            "gap_min_iou": config.gap_min_iou,
        },
        "scores": [
            _score("dark_target", (1, 0, 1), 1.0, 0.5, False),
            _score("ais_gap", (1, 0, 0), 1.0, 1.0, True),
            _score("implausible_jump", (1, 0, 0), 1.0, 1.0, True),
        ],
        "dark_targets_injected": 2,
        "dark_targets_found": 1,
        "untraceable_events": 0,
        "unreadable_files": [],
    }


def test_type_without_injection_or_detection_does_not_pass(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    batch = _load(database, tmp_path, _gap_and_dark())
    _write_truth(truth_dir, batch, dark=("RF-DARK",), gaps=(_GAP,))

    scores = _report(client, batch)["scores"]

    assert scores[2] == _score("implausible_jump", (0, 0, 0), None, None, False)


def test_each_batch_is_scored_on_its_own_events(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    first = _load(database, tmp_path, [*_gap_and_dark(), *_jump()])
    second = _load(database, tmp_path, [_rf("RF-B", "2026-02-01T00:00:00Z")], "b.jsonl")
    jump = {"content_hash": _content_hash(database, first, 6), "mmsi": "999000002"}
    _write_truth(truth_dir, first, dark=("RF-DARK",), gaps=(_GAP,), jumps=(jump,), seed=1)
    _write_truth(truth_dir, second, dark=("RF-B",), seed=2)

    first_report = _report(client, first)
    second_report = _report(client, second)

    assert (first_report["seed"], second_report["seed"]) == (1, 2)
    assert [(s["tp"], s["fp"], s["fn"]) for s in first_report["scores"]] == [
        (1, 0, 0),
        (1, 0, 0),
        (1, 0, 0),
    ]
    assert [(s["tp"], s["fp"], s["fn"]) for s in second_report["scores"]] == [
        (1, 0, 0),
        (0, 0, 0),
        (0, 0, 0),
    ]


def test_events_on_content_shared_with_an_earlier_batch_are_scored(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    shared = [*_gap_and_dark(), *_jump()]
    first = _load(database, tmp_path, shared)
    # 重複內容由第一批持有，事件錨定在第一批的原始訊息上
    second = _load(database, tmp_path, [*shared, _rf("RF-NEW", "2026-02-01T00:00:00Z")], "b.jsonl")
    jump = {"content_hash": _content_hash(database, first, 6), "mmsi": "999000002"}
    _write_truth(truth_dir, second, dark=("RF-DARK", "RF-NEW"), gaps=(_GAP,), jumps=(jump,))

    report = _report(client, second)

    assert [(s["tp"], s["fp"], s["fn"]) for s in report["scores"]] == [
        (2, 0, 0),
        (1, 0, 0),
        (1, 0, 0),
    ]


def test_without_matching_file_lists_unreadable_names(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    batch = _load(database, tmp_path, _gap_and_dark())
    (truth_dir / "broken.json").write_text("{", encoding="utf-8")
    (truth_dir / "other.json").write_text(json.dumps({"raw_sha256": "0"}), encoding="utf-8")

    report = _report(client, batch)

    assert report["status"] == "no_ground_truth"
    assert report["scores"] == []
    assert report["unreadable_files"] == ["broken.json"]
    for name in ("seed", "dark_targets_injected", "dark_targets_found", "untraceable_events"):
        assert report[name] is None


@pytest.mark.parametrize(
    "broken",
    [
        {},
        {"seed": "not-a-number"},
        {"seed": 7, "injections": []},
        {
            "seed": 7,
            "injections": {
                "dark_target": [],
                "ais_gap": [_GAP | {"last_ais_before": "yesterday"}],
                "implausible_jump": [],
            },
        },
    ],
)
def test_invalid_ground_truth_is_reported(
    client: TestClient,
    database: Database,
    tmp_path: Path,
    truth_dir: Path,
    broken: dict[str, Any],
) -> None:
    batch = _load(database, tmp_path, _gap_and_dark())
    document = {"raw_sha256": batch.content_sha256} | broken
    (truth_dir / "truth.json").write_text(json.dumps(document), encoding="utf-8")

    response = client.get(_URL, params={"batch_id": batch.batch_id})

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "ground_truth_invalid"
    assert str(tmp_path) not in response.text


@pytest.mark.parametrize(
    ("params", "status_code", "code"),
    [
        ({"batch_id": "batch-0000000000000000"}, 404, "batch_not_found"),
        ({"batch_id": "batch-nope"}, 422, "invalid_request"),
        ({}, 422, "invalid_request"),
    ],
)
def test_report_request_errors(
    client: TestClient, params: dict[str, str], status_code: int, code: str
) -> None:
    response = client.get(_URL, params=params)

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code


def _assert_prerequisite_error(client: TestClient, batch: RawBatch) -> None:
    response = client.get(_URL, params={"batch_id": batch.batch_id})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "stage_prerequisite"
    assert "品質" not in response.json()["error"]["message"]


def test_landed_only_batch_is_a_prerequisite_error(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = make_batch(tmp_path, _gap_and_dark())
    run_landing(database, batch)

    _assert_prerequisite_error(client, batch)


def test_stale_downstream_stage_is_a_prerequisite_error(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path, _gap_and_dark())
    run_single_stage(database, "enrich_correlate", batch.batch_id, CONFIG)

    _assert_prerequisite_error(client, batch)


def _land_and_run(database: Database, batch: RawBatch, *stages: Stage) -> None:
    run_landing(database, batch)
    for stage in stages:
        run_single_stage(database, stage, batch.batch_id, CONFIG)


@pytest.mark.parametrize("stale", [False, True])
def test_unready_owner_of_shared_content_is_a_prerequisite_error(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path, stale: bool
) -> None:
    shared = [*_gap_and_dark(), *_jump()]
    owner = make_batch(tmp_path, shared)
    _land_and_run(database, owner, "normalize", "dedupe_validate", "enrich_correlate")
    if stale:
        run_single_stage(database, "serve", owner.batch_id, CONFIG)
        run_single_stage(database, "enrich_correlate", owner.batch_id, CONFIG)
    later = _load(database, tmp_path, [*shared, _rf("RF-NEW", "2026-02-01T00:00:00Z")], "b.jsonl")
    jump = {"content_hash": _content_hash(database, owner, 6), "mmsi": "999000002"}
    _write_truth(truth_dir, later, dark=("RF-DARK", "RF-NEW"), gaps=(_GAP,), jumps=(jump,))

    response = client.get(_URL, params={"batch_id": later.batch_id})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "stage_prerequisite"
    assert owner.batch_id in error["message"]
    assert "重跑該批次的管線" in error["message"]

    run_single_stage(database, "serve", owner.batch_id, CONFIG)

    assert [(s["tp"], s["fp"], s["fn"]) for s in _report(client, later)["scores"]] == [
        (2, 0, 0),
        (1, 0, 0),
        (1, 0, 0),
    ]


def test_unready_batch_without_shared_content_has_no_effect(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    unready = make_batch(tmp_path, _gap_and_dark())
    # 未就緒批次須持有內容，否則檢查所有批次的錯誤寫法也會通過
    _land_and_run(database, unready, "normalize", "dedupe_validate", "enrich_correlate")
    other = _load(database, tmp_path, [_rf("RF-B", "2026-02-01T00:00:00Z")], "b.jsonl")
    _write_truth(truth_dir, other, dark=("RF-B",))

    assert _report(client, other)["dark_targets_found"] == 1
