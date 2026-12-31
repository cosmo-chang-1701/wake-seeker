from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.classifier import RuleBaselineClassifier
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch
from api.pipeline.runner import run_pipeline, run_single_stage
from api.pipeline.serve import serve_batch
from api.tests.factories import FixedClassifier, copy_features, make_batch, message, rf

CONFIG = load_pipeline_config()
ACTIVE = RuleBaselineClassifier(CONFIG.classifier)


def test_empty_database_still_lists_the_active_model(client: TestClient) -> None:
    response = client.get("/api/models")

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "model_name": ACTIVE.name,
                "model_version": ACTIVE.version,
                "feature_version": ACTIVE.feature_version,
                "is_active": True,
                "inference_count": 0,
                "detection_count": 0,
                "label_counts": {"known_vessel": 0, "unknown_target": 0, "noise": 0},
                "avg_duration_ms": None,
                "max_duration_ms": None,
                "first_inferred_at": None,
                "last_inferred_at": None,
            }
        ],
        "total": 1,
    }


def _load(database: Database, tmp_path: Path) -> RawBatch:
    """三筆 RF 偵測：兩筆強訊號、一筆弱訊號。"""
    messages = [
        message(
            "rf",
            rf(event_id=name, signal_strength_dbm=dbm),
            "2026-01-01T00:00:05.000Z",
        )
        for name, dbm in (("RF-1", -65.0), ("RF-2", -66.0), ("RF-3", -95.0))
    ]
    batch = make_batch(tmp_path, messages)
    run_pipeline(database, batch, CONFIG)
    return batch


def test_statistics_are_grouped_by_version(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    _load(database, tmp_path)
    # 直接改列以模擬舊版本留下的紀錄與已知的耗時
    database.execute("UPDATE inference_records SET duration_ms = 2.0")
    raw_ids = database.fetch_all("SELECT raw_id FROM inference_records ORDER BY raw_id")
    database.execute(
        "UPDATE inference_records SET duration_ms = 5.0 WHERE raw_id = ?",
        (raw_ids[1]["raw_id"],),
    )
    database.execute(
        "UPDATE inference_records SET model_version = '0.9' WHERE raw_id = ?",
        (raw_ids[2]["raw_id"],),
    )

    body = client.get("/api/models").json()

    assert body["total"] == 2
    current, old = body["items"]
    assert (current["model_version"], current["is_active"]) == (ACTIVE.version, True)
    assert (current["inference_count"], current["detection_count"]) == (2, 2)
    assert current["label_counts"] == {"known_vessel": 0, "unknown_target": 2, "noise": 0}
    assert (current["avg_duration_ms"], current["max_duration_ms"]) == (3.5, 5.0)
    assert current["first_inferred_at"] <= current["last_inferred_at"]
    assert (old["model_version"], old["is_active"], old["inference_count"]) == ("0.9", False, 1)
    assert old["label_counts"] == {"known_vessel": 0, "unknown_target": 0, "noise": 1}
    assert old["detection_count"] == 1


def _active_item(client: TestClient) -> dict[str, Any]:
    (item,) = client.get("/api/models").json()["items"]
    return item


def test_reruns_grow_only_the_inference_count(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path)
    first = _active_item(client)
    labels = first["label_counts"]
    assert (first["inference_count"], first["detection_count"], sum(labels.values())) == (3, 3, 3)

    for runs in (2, 3):
        run_single_stage(database, "serve", batch.batch_id, CONFIG)

        item = _active_item(client)
        assert item["inference_count"] == 3 * runs
        assert (item["detection_count"], item["label_counts"]) == (3, labels)


def test_only_the_latest_label_of_each_detection_is_counted(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path)
    original = _active_item(client)["label_counts"]
    assert original["noise"] < 3

    relabelled = FixedClassifier(ACTIVE.name, ACTIVE.version, ACTIVE.feature_version, "noise")
    serve_batch(database, batch.batch_id, CONFIG, relabelled)

    item = _active_item(client)
    assert (item["inference_count"], item["detection_count"]) == (6, 3)
    assert item["label_counts"] == {"known_vessel": 0, "unknown_target": 0, "noise": 3}

    serve_batch(database, batch.batch_id, CONFIG)

    item = _active_item(client)
    assert (item["inference_count"], item["detection_count"]) == (9, 3)
    assert item["label_counts"] == original


def test_each_version_keeps_its_own_latest_labels(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path)
    # 使用中版本推論兩次，各版本的序號才會不同
    serve_batch(database, batch.batch_id, CONFIG)
    original = _active_item(client)["label_counts"]
    copy_features(database, ACTIVE.feature_version, "next-features")
    for classifier in (
        FixedClassifier(ACTIVE.name, "next-model", ACTIVE.feature_version, "noise"),
        FixedClassifier(ACTIVE.name, ACTIVE.version, "next-features", "known_vessel"),
    ):
        serve_batch(database, batch.batch_id, CONFIG, classifier)

    items = {
        (item["model_version"], item["feature_version"]): (
            item["inference_count"],
            item["detection_count"],
            item["label_counts"],
        )
        for item in client.get("/api/models").json()["items"]
    }

    assert items == {
        (ACTIVE.version, ACTIVE.feature_version): (6, 3, original),
        ("next-model", ACTIVE.feature_version): (
            3,
            3,
            {"known_vessel": 0, "unknown_target": 0, "noise": 3},
        ),
        (ACTIVE.version, "next-features"): (
            3,
            3,
            {"known_vessel": 3, "unknown_target": 0, "noise": 0},
        ),
    }


def test_durations_and_times_cover_superseded_inferences(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path)
    serve_batch(database, batch.batch_id, CONFIG)
    early, late = "2026-01-01T00:00:00.000Z", "2026-01-02T00:00:00.000Z"
    # 直接改列以取得已知值；較長的耗時與較早的時間只在舊紀錄上
    for sequence, duration_ms, inferred_at in ((1, 7.0, early), (2, 1.0, late)):
        database.execute(
            "UPDATE inference_records SET duration_ms = ?, inferred_at = ?"
            " WHERE inference_seq = ?",
            (duration_ms, inferred_at, sequence),
        )

    item = _active_item(client)

    assert (item["avg_duration_ms"], item["max_duration_ms"]) == (4.0, 7.0)
    assert (item["first_inferred_at"], item["last_inferred_at"]) == (early, late)
