import sqlite3
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline import runner
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch
from api.pipeline.runner import _PIPELINE_LOCK, run_landing
from api.routes import pipeline
from api.tests.factories import ais, heartbeat, make_batch, message, rf

_RUN = "/api/pipeline/run"
_RUNS = "/api/pipeline/runs"
_RECEIVED = "2026-01-01T00:00:05.000Z"
_STAGES = ["normalize", "dedupe_validate", "enrich_correlate", "serve"]
_SECRET = "secret-detail-7f3a"


def _batch(tmp_path: Path) -> RawBatch:
    return make_batch(
        tmp_path,
        [
            message("heartbeat", heartbeat(), _RECEIVED),
            message("ais", ais(), _RECEIVED),
            message("rf", rf(), _RECEIVED),
        ],
    )


@pytest.fixture
def batch_id(database: Database, tmp_path: Path) -> str:
    """只完成落地的批次。"""
    batch = _batch(tmp_path)
    run_landing(database, batch)
    return batch.batch_id


def _explode(*args: object) -> None:
    raise RuntimeError(_SECRET)


def test_ingest_then_full_run_gives_balanced_report(client: TestClient, tmp_path: Path) -> None:
    _batch(tmp_path)
    ingested = client.post(
        "/api/ingest/batch",
        content=(tmp_path / "batch.jsonl").read_bytes(),
        headers={"Content-Type": "application/x-ndjson"},
    ).json()

    response = client.post(_RUN, json={"batch_id": ingested["batch_id"]})

    assert response.status_code == 200
    body = response.json()
    assert [stage["stage"] for stage in body["stages"]] == _STAGES
    assert body["stages"][0]["input_count"] == 3
    assert body["stale_stages"] == []
    report = client.get("/api/quality/report", params={"batch_id": ingested["batch_id"]})
    assert report.status_code == 200
    assert report.json()["total"]["balanced"] is True


def test_single_stage_reports_stale_stages(client: TestClient, batch_id: str) -> None:
    for index, stage in enumerate(_STAGES):
        response = client.post(_RUN, json={"batch_id": batch_id, "stage": stage})

        assert response.status_code == 200
        assert [item["stage"] for item in response.json()["stages"]] == [stage]
        assert response.json()["stale_stages"] == _STAGES[index + 1 :]
        if stage == "normalize":
            report = client.get("/api/quality/report", params={"batch_id": batch_id})
            assert report.status_code == 409
            assert report.json()["error"]["code"] == "stage_prerequisite"


def test_missing_prerequisite_is_reported_and_recorded(
    client: TestClient, batch_id: str
) -> None:
    response = client.post(_RUN, json={"batch_id": batch_id, "stage": "serve"})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "stage_prerequisite"
    assert "尚未執行" in error["message"]
    assert "品質報告" not in error["message"]
    latest = client.get(_RUNS).json()["items"][0]
    assert latest["status"] == "failed"
    assert [stage["stage"] for stage in latest["stages"]] == ["serve"]
    assert latest["stages"][0]["error"]


def test_failed_prerequisite_message_omits_the_report(
    client: TestClient, batch_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.post(_RUN, json={"batch_id": batch_id}).status_code == 200
    with monkeypatch.context() as patched:
        patched.setattr(runner, "dedupe_and_validate_batch", _explode)
        client.post(_RUN, json={"batch_id": batch_id, "stage": "dedupe_validate"})

    response = client.post(_RUN, json={"batch_id": batch_id, "stage": "enrich_correlate"})

    assert response.status_code == 409
    message_text = response.json()["error"]["message"]
    assert "失敗，請重跑成功後再繼續" in message_text
    assert "品質報告" not in message_text


def test_run_list_hides_unexpected_error_text(
    client: TestClient, database: Database, batch_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "normalize_batch", _explode)
    client.post(_RUN, json={"batch_id": batch_id, "stage": "normalize"})

    response = client.get(_RUNS)

    failed = response.json()["items"][0]["stages"][0]
    assert failed["error"] == "執行失敗（RuntimeError），詳情請查看伺服器日誌"
    assert _SECRET not in response.text
    stored = database.fetch_all("SELECT error FROM pipeline_runs WHERE status = 'failed'")
    assert stored == [{"error": f"RuntimeError: {_SECRET}"}]


def test_run_list_keeps_project_error_messages(
    client: TestClient, database: Database, batch_id: str
) -> None:
    client.post(_RUN, json={"batch_id": batch_id, "stage": "serve"})
    unknown = "batch-0000000000000000"
    with pytest.raises(LookupError):
        runner.run_single_stage(database, "normalize", unknown, load_pipeline_config())

    lookup, prerequisite, landing = client.get(_RUNS).json()["items"]

    assert lookup["stages"][0]["error"] == f"批次 {unknown} 尚未落地"
    message_text = prerequisite["stages"][0]["error"]
    assert message_text.startswith(f"批次 {batch_id} 尚未執行")
    assert message_text.endswith("階段")
    assert landing["stages"][0]["error"] is None


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        (f"KeyError: {_SECRET}", "執行失敗（KeyError），詳情請查看伺服器日誌"),
        (
            f"OperationalError: {_SECRET}\nLookupError: x",
            "執行失敗（OperationalError），詳情請查看伺服器日誌",
        ),
        (f"{_SECRET} 沒有型別前綴", "執行失敗，詳情請查看伺服器日誌"),
    ],
)
def test_run_list_sanitizes_stored_errors(
    client: TestClient, database: Database, batch_id: str, stored: str, shown: str
) -> None:
    with database.transaction():
        database.execute("UPDATE pipeline_runs SET error = ?, status = 'failed'", (stored,))

    response = client.get(_RUNS)

    assert response.json()["items"][0]["stages"][0]["error"] == shown
    assert _SECRET not in response.text


@pytest.mark.parametrize(
    ("stage", "function", "failed"),
    [
        (None, "dedupe_and_validate_batch", "dedupe_validate"),
        ("normalize", "normalize_batch", "normalize"),
    ],
)
def test_stage_failure_names_the_stage_without_internal_text(
    client: TestClient,
    batch_id: str,
    monkeypatch: pytest.MonkeyPatch,
    stage: str | None,
    function: str,
    failed: str,
) -> None:
    monkeypatch.setattr(runner, function, _explode)

    response = client.post(_RUN, json={"batch_id": batch_id, "stage": stage})

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "pipeline_failed"
    assert f"{failed} 階段" in response.json()["error"]["message"]
    assert "執行紀錄" in response.json()["error"]["message"]
    assert _SECRET not in response.text


@pytest.mark.parametrize(
    ("body", "status_code", "code"),
    [
        ({"batch_id": "batch-0000000000000000"}, 404, "batch_not_found"),
        ({"batch_id": "batch-XYZ"}, 422, "invalid_request"),
        ({"batch_id": "batch-0000000000000000", "stage": "landing"}, 422, "invalid_request"),
    ],
)
def test_rejected_run_requests_record_nothing(
    client: TestClient, body: dict[str, str], status_code: int, code: str
) -> None:
    response = client.post(_RUN, json=body)

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
    assert client.get(_RUNS).json() == {"items": [], "total": 0}


def test_busy_pipeline_is_reported(
    client: TestClient, database: Database, batch_id: str
) -> None:
    with database.exclusive(_PIPELINE_LOCK) as acquired:
        assert acquired
        response = client.post(_RUN, json={"batch_id": batch_id})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "pipeline_busy"


@pytest.mark.parametrize("stage", [None, "normalize"])
def test_locked_sqlite_run_is_reported_as_unavailable(
    client: TestClient, database: Database, batch_id: str, stage: str | None
) -> None:
    if database.dialect != "sqlite":
        pytest.skip("僅 SQLite 有鎖等待逾時")
    database.execute("PRAGMA busy_timeout = 50")
    holder = sqlite3.connect(
        database.fetch_all("PRAGMA database_list")[0]["file"], isolation_level=None
    )
    try:
        holder.execute("BEGIN IMMEDIATE")
        response = client.post(_RUN, json={"batch_id": batch_id, "stage": stage})
    finally:
        holder.close()

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "locked" not in response.text


def test_run_list_is_newest_first_and_paged(
    client: TestClient, database: Database, batch_id: str
) -> None:
    full = client.post(_RUN, json={"batch_id": batch_id}).json()
    # 未落地批次的失敗紀錄，沒有對應的 ingest_batches 資料列
    unknown = "batch-0000000000000000"
    with pytest.raises(LookupError):
        runner.run_single_stage(database, "normalize", unknown, load_pipeline_config())

    body = client.get(_RUNS).json()

    assert body["total"] == 3
    orphan, latest_full, landing = body["items"]
    assert (orphan["batch_id"], orphan["source_name"], orphan["status"]) == (
        unknown,
        None,
        "failed",
    )
    assert latest_full["run_id"] == full["run_id"]
    assert latest_full["source_name"] == "batch.jsonl"
    assert latest_full["status"] == "success"
    assert [stage["stage"] for stage in latest_full["stages"]] == _STAGES
    assert latest_full["duration_ms"] == sum(
        stage["duration_ms"] for stage in latest_full["stages"]
    )
    assert latest_full["started_at"] == latest_full["stages"][0]["started_at"]
    assert latest_full["finished_at"] == latest_full["stages"][-1]["finished_at"]
    assert [stage["stage"] for stage in landing["stages"]] == ["landing"]

    filtered = client.get(_RUNS, params={"batch_id": batch_id, "limit": 1, "offset": 1}).json()
    assert filtered == {"items": [landing], "total": 2}


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 201}, {"offset": -1}, {"offset": 2**63}, {"batch_id": "x"}],
)
def test_run_list_validates_parameters(client: TestClient, params: dict[str, object]) -> None:
    response = client.get(_RUNS, params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_unknown_field_is_rejected_without_echoing_its_name(
    client: TestClient, batch_id: str
) -> None:
    response = client.post(_RUN, json={"batch_id": batch_id, _SECRET: 1, f"{_SECRET}-2": 2})

    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "invalid_request",
        "message": "請求參數不符規定：body（含有未定義的欄位）",
    }
    assert _SECRET not in response.text
    assert [run["stages"][0]["stage"] for run in client.get(_RUNS).json()["items"]] == ["landing"]


@pytest.mark.parametrize(
    "error_type", [psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled]
)
@pytest.mark.parametrize("stage", [None, "dedupe_validate"])
def test_timeout_during_run_is_unavailable_and_records_the_failed_stage(
    client: TestClient,
    batch_id: str,
    monkeypatch: pytest.MonkeyPatch,
    stage: str | None,
    error_type: type[psycopg.OperationalError],
) -> None:
    if stage is not None:
        assert client.post(_RUN, json={"batch_id": batch_id, "stage": "normalize"}).is_success

    def time_out(*args: object) -> None:
        raise error_type(_SECRET)

    monkeypatch.setattr(runner, "dedupe_and_validate_batch", time_out)

    response = client.post(_RUN, json={"batch_id": batch_id, "stage": stage})

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert _SECRET not in response.text
    # 完整執行時先前的階段已提交，紀錄須呈現停在哪個階段
    stages = client.get(_RUNS).json()["items"][0]["stages"]
    expected = [("normalize", "success")] if stage is None else []
    expected.append(("dedupe_validate", "failed"))
    assert [(item["stage"], item["status"]) for item in stages] == expected


@pytest.mark.parametrize(
    ("stage", "function"), [(None, "rerun_batch"), ("normalize", "run_single_stage")]
)
def test_run_lifts_the_statement_timeout_before_executing(
    client: TestClient,
    batch_id: str,
    monkeypatch: pytest.MonkeyPatch,
    stage: str | None,
    function: str,
) -> None:
    calls: list[object] = []
    execute = getattr(pipeline, function)

    def run(*args: Any) -> Any:
        calls.append("execute")
        return execute(*args)

    monkeypatch.setattr(Database, "set_timeouts", lambda self, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(pipeline, function, run)

    assert client.post(_RUN, json={"batch_id": batch_id, "stage": stage}).status_code == 200

    assert calls == [{"statement_s": 0}, "execute"]
