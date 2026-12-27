from pathlib import Path

from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.classifier import RuleBaselineClassifier
from api.pipeline.config import load_pipeline_config
from api.pipeline.runner import run_pipeline
from api.tests.factories import make_batch, message, rf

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
                "label_counts": {"known_vessel": 0, "unknown_target": 0, "noise": 0},
                "avg_duration_ms": None,
                "max_duration_ms": None,
                "first_inferred_at": None,
                "last_inferred_at": None,
            }
        ],
        "total": 1,
    }


def test_statistics_are_grouped_by_version(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    messages = [
        message(
            "rf",
            rf(event_id=name, signal_strength_dbm=dbm),
            "2026-01-01T00:00:05.000Z",
        )
        for name, dbm in (("RF-1", -65.0), ("RF-2", -66.0), ("RF-3", -95.0))
    ]
    run_pipeline(database, make_batch(tmp_path, messages), CONFIG)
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
    assert current["inference_count"] == 2
    assert current["label_counts"] == {"known_vessel": 0, "unknown_target": 2, "noise": 0}
    assert (current["avg_duration_ms"], current["max_duration_ms"]) == (3.5, 5.0)
    assert current["first_inferred_at"] <= current["last_inferred_at"]
    assert (old["model_version"], old["is_active"], old["inference_count"]) == ("0.9", False, 1)
    assert old["label_counts"] == {"known_vessel": 0, "unknown_target": 0, "noise": 1}
