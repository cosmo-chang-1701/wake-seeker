"""批次評估報告端點。"""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch, RawMessage
from api.pipeline.quality import METRICS, measure_batch
from api.pipeline.queries import StagePrerequisiteError
from api.pipeline.runner import run_landing, run_pipeline, run_single_stage
from api.pipeline.serve import serve_batch
from api.routes.quality import get_ground_truth_dir
from api.tests.factories import ais, heartbeat, make_batch, message, rf
from eval.config import load_eval_config

CONFIG = load_pipeline_config()
Stage = Literal["normalize", "dedupe_validate", "enrich_correlate", "serve"]
_URL = "/api/evaluation/report"
_RECEIVED = "2026-02-01T00:00:05.000Z"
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


_OUTAGE = {
    "station_id": "ST-1",
    "start": "2026-01-01T03:00:00Z",
    "end": "2026-01-01T03:03:00Z",
}


def _heartbeats(*statuses: str) -> list[RawMessage]:
    """自 03:00 起每分鐘一筆心跳。"""
    return [
        message(
            "heartbeat",
            heartbeat(timestamp=f"2026-01-01T03:{minute:02d}:00Z", status=status),
            _RECEIVED,
        )
        for minute, status in enumerate(statuses)
    ]


def _outage() -> list[RawMessage]:
    return _heartbeats("degraded", "degraded", "degraded", "online")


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
    stations: tuple[dict[str, str], ...] | None = None,
    seed: int = 7,
) -> None:
    """stations 為 None 時省略該鍵，即舊版對帳檔。"""
    document: dict[str, Any] = {
        "seed": seed,
        "raw_sha256": batch.content_sha256,
        "injections": {
            "dark_target": [{"rf_event_ids": [event_id]} for event_id in dark],
            "ais_gap": list(gaps),
            "implausible_jump": list(jumps),
        },
    }
    if stations is not None:
        document["injections"]["station_degraded"] = list(stations)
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
    batch = _load(database, tmp_path, [*_gap_and_dark(), *_jump(), *_outage()])
    # 跳變事件錨定在第二筆跳變軌跡點，即本批次第 6 行
    jumped = _content_hash(database, batch, 6)
    _write_truth(
        truth_dir,
        batch,
        dark=("RF-DARK", "RF-ABSENT"),
        gaps=(_GAP,),
        jumps=({"content_hash": jumped, "mmsi": "999000002"},),
        stations=(_OUTAGE,),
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
            _score("station_degraded", (1, 0, 0), 1.0, 1.0, True),
        ],
        "dark_targets_injected": 2,
        "dark_targets_found": 1,
        "untraceable_events": 0,
        "unreadable_files": [],
    }


def test_old_ground_truth_omits_station_scores(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    batch = _load(database, tmp_path, [*_gap_and_dark(), *_outage()])
    _write_truth(truth_dir, batch, dark=("RF-DARK",), gaps=(_GAP,))

    report = _report(client, batch)

    assert report["status"] == "available"
    assert [s["event_type"] for s in report["scores"]] == [
        "dark_target",
        "ais_gap",
        "implausible_jump",
    ]


def test_empty_station_label_scores_the_event_as_false_positive(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    batch = _load(database, tmp_path, [*_gap_and_dark(), *_outage()])
    _write_truth(truth_dir, batch, dark=("RF-DARK",), gaps=(_GAP,), stations=())

    scores = _report(client, batch)["scores"]

    assert scores[3] == _score("station_degraded", (0, 1, 0), 0.0, None, False)


@pytest.mark.parametrize(
    "stations",
    [
        None,
        {},
        [{"start": _OUTAGE["start"], "end": _OUTAGE["end"]}],
        [_OUTAGE | {"end": "later"}],
        [_OUTAGE | {"end": _OUTAGE["start"]}],
        [_OUTAGE | {"start": _OUTAGE["end"], "end": _OUTAGE["start"]}],
    ],
)
def test_malformed_station_label_is_reported(
    client: TestClient,
    database: Database,
    tmp_path: Path,
    truth_dir: Path,
    stations: object,
) -> None:
    batch = _load(database, tmp_path, _gap_and_dark())
    _write_truth(truth_dir, batch, stations=())
    path = truth_dir / f"{batch.batch_id}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["injections"]["station_degraded"] = stations
    path.write_text(json.dumps(document), encoding="utf-8")

    response = client.get(_URL, params={"batch_id": batch.batch_id})

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "ground_truth_invalid"
    assert "station_degraded" in response.json()["error"]["message"]


@pytest.mark.parametrize("end", [_GAP["last_ais_before"], "2025-12-31T23:00:00Z"])
def test_gap_label_must_start_before_it_ends(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path, end: str
) -> None:
    batch = _load(database, tmp_path, _gap_and_dark())
    _write_truth(truth_dir, batch, gaps=(_GAP | {"first_ais_after": end},))

    response = client.get(_URL, params={"batch_id": batch.batch_id})

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "ground_truth_invalid"
    assert "ais_gap" in response.json()["error"]["message"]


@pytest.mark.parametrize(
    ("first_beats", "counts"),
    [
        # 後到批次的事件自 03:03 起算，與標籤重疊足夠；先前批次的事件成為誤報
        (3, (1, 1, 0)),
        # 兩個事件各只涵蓋一半，重疊都不足
        (4, (0, 2, 1)),
    ],
)
def test_overlapping_batches_split_one_outage_and_lower_the_score(
    client: TestClient,
    database: Database,
    tmp_path: Path,
    truth_dir: Path,
    first_beats: int,
    counts: tuple[int, int, int],
) -> None:
    statuses = ["degraded"] * 7 + ["online"]
    _load(database, tmp_path, _heartbeats(*statuses[:first_beats]))
    later = _load(database, tmp_path, _heartbeats(*statuses), "b.jsonl")
    outage = _OUTAGE | {"end": "2026-01-01T03:07:00Z"}
    _write_truth(truth_dir, later, stations=(outage,))

    score = _report(client, later)["scores"][3]

    assert (score["tp"], score["fp"], score["fn"]) == counts


def test_unrelated_batch_without_station_correlations_does_not_block(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    _load(database, tmp_path, _outage())
    _drop_station_processing(database)
    other = _load(database, tmp_path, [_rf("RF-B", "2026-02-01T00:00:00Z")], "b.jsonl")
    _write_truth(truth_dir, other, dark=("RF-B",))

    assert _report(client, other)["dark_targets_found"] == 1


def _drop_station_processing(database: Database) -> None:
    """模擬升級前處理過的資料庫：階段紀錄成功，但沒有站台關聯與事件。"""
    with database.transaction():
        database.execute(
            "DELETE FROM event_correlations WHERE event_id IN"
            " (SELECT event_id FROM events WHERE event_type = 'station_degraded')"
        )
        database.execute("DELETE FROM events WHERE event_type = 'station_degraded'")
        database.execute("DELETE FROM correlations WHERE kind = 'station_heartbeat'")


@pytest.mark.parametrize("shared", [False, True])
def test_batch_without_station_correlations_is_a_prerequisite_error(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path, shared: bool
) -> None:
    owner = _load(database, tmp_path, [*_gap_and_dark(), *_outage()])
    target = owner
    if shared:
        messages = [*_gap_and_dark(), *_outage(), _rf("RF-NEW", "2026-02-01T00:00:00Z")]
        target = _load(database, tmp_path, messages, "b.jsonl")
    _write_truth(truth_dir, target, dark=("RF-DARK",), gaps=(_GAP,), stations=(_OUTAGE,))
    _drop_station_processing(database)

    response = client.get(_URL, params={"batch_id": target.batch_id})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "stage_prerequisite"
    assert owner.batch_id in error["message"]
    assert "enrich_correlate 與 serve" in error["message"]

    run_single_stage(database, "enrich_correlate", owner.batch_id, CONFIG)
    run_single_stage(database, "serve", owner.batch_id, CONFIG)

    assert _report(client, target)["scores"][3]["tp"] == 1


def test_online_only_heartbeats_need_no_station_correlation(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    batch = _load(database, tmp_path, [*_gap_and_dark(), *_heartbeats("online", "online")])
    _write_truth(truth_dir, batch, dark=("RF-DARK",), gaps=(_GAP,), stations=())

    assert _report(client, batch)["status"] == "available"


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


def test_match_to_a_removed_fix_is_refused_until_the_owner_reruns_it(
    client: TestClient, database: Database, tmp_path: Path, truth_dir: Path
) -> None:
    fix = _ais("2026-01-01T00:00:00Z")
    first = _load(database, tmp_path, [fix])
    second = _load(database, tmp_path, [fix, _rf("RF-B", "2026-01-01T00:00:00Z")], "b.jsonl")
    _write_truth(truth_dir, second)
    # 品質報告端點會嚴格驗證對帳檔的 counts 與 members；補上此批實測值以通過結構檢查
    measured = measure_batch(database, second.batch_id)
    truth_path = truth_dir / f"{second.batch_id}.json"
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    truth["counts"] = {name: source.counts for name, source in measured.sources.items()}
    truth["members"] = {
        name: {
            metric: dict(source.members[metric])
            if metric == "duplicate"
            else list(source.members[metric].elements())
            for metric in METRICS
            if metric != "received"
        }
        for name, source in measured.sources.items()
    }
    truth_path.write_text(json.dumps(truth), encoding="utf-8")
    (match,) = database.fetch_all(
        "SELECT batch_id, matched_raw_id FROM correlations WHERE kind = 'rf_ais'"
    )
    assert (match["batch_id"], match["matched_raw_id"]) == (
        second.batch_id,
        f"{first.batch_id}:000001",
    )

    # 第一批以較嚴格的航速上限重跑，第二批比對到的定位（12 節）移入隔離區
    run_single_stage(database, "dedupe_validate", first.batch_id, replace(CONFIG, sog_max=10.0))
    # 第一批自身跑完下游階段，之後的拒絕才只來自第二批失效的比對
    run_single_stage(database, "enrich_correlate", first.batch_id, CONFIG)
    run_single_stage(database, "serve", first.batch_id, CONFIG)

    expected = f"請對批次 {second.batch_id} 依序執行 enrich_correlate 與 serve"
    # 直接呼叫階段函式：經 run_single_stage 會留下失敗紀錄，兩個端點就改由階段檢查擋下
    with pytest.raises(StagePrerequisiteError, match=expected):
        serve_batch(database, second.batch_id, CONFIG)
    params = {"batch_id": second.batch_id}
    correlation = client.get("/api/quality/report", params=params).json()["correlation"]
    assert correlation["status"] == "not_available"
    assert expected in correlation["reason"]
    _assert_prerequisite_error(client, second)
    assert expected in client.get(_URL, params=params).json()["error"]["message"]

    run_single_stage(database, "enrich_correlate", second.batch_id, CONFIG)
    run_single_stage(database, "serve", second.batch_id, CONFIG)

    correlation = client.get("/api/quality/report", params=params).json()["correlation"]
    assert (correlation["status"], correlation["unmatched"]) == ("available", 1)
    assert _report(client, second)["status"] == "available"
