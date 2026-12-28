"""M3 端到端流程：以完整合成批次，只透過 HTTP 走過匯入、管線、查詢與處置。

整批資料量大且 CI 有時間上限，故僅以 SQLite 執行，整個模組只載入一次。
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.routes.quality import get_ground_truth_dir
from simulator.output import write_batch

_SEED = 42
_NDJSON = {"Content-Type": "application/x-ndjson"}
# 評估腳本尚未評分 station_degraded，故可產生的事件類型多於評估報告的類型
_EVALUATED_TYPES = {"dark_target", "ais_gap", "implausible_jump"}
_PRODUCED_TYPES = _EVALUATED_TYPES | {"station_degraded"}


@dataclass(frozen=True)
class Workflow:
    client: TestClient
    content: bytes
    ingest: dict[str, Any]
    report: dict[str, Any]

    @property
    def batch_id(self) -> str:
        return str(self.ingest["batch_id"])


def _get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _upload(client: TestClient, content: bytes) -> dict[str, Any]:
    response = client.post("/api/ingest/batch", content=content, headers=_NDJSON)
    assert response.status_code == 200, response.text
    return dict(response.json())


def _run_pipeline(client: TestClient, batch_id: str) -> None:
    response = client.post("/api/pipeline/run", json={"batch_id": batch_id})
    assert response.status_code == 200, response.text


@pytest.fixture(scope="module")
def workflow(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Workflow]:
    root = tmp_path_factory.mktemp("workflow")
    batch = write_batch(_SEED, root / "raw", root / "ground_truth")
    content = batch.raw_path.read_bytes()
    with pytest.MonkeyPatch.context() as patch:
        # 不覆寫 get_database：連同啟動時的 migration 與逐請求連線一併驗證
        patch.setenv("DATABASE_URL", f"sqlite:///{root / 'workflow.db'}")
        app = create_app()
        app.dependency_overrides[get_ground_truth_dir] = lambda: root / "ground_truth"
        with TestClient(app) as client:
            ingest = _upload(client, content)
            _run_pipeline(client, ingest["batch_id"])
            report = _get(client, "/api/quality/report", batch_id=ingest["batch_id"])
            yield Workflow(client, content, ingest, report)


def _events(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    listing = _get(client, "/api/events", limit=1000, **params)
    assert listing["total"] == len(listing["items"])
    return list(listing["items"])


def test_report_reconciles_and_reimport_changes_nothing(workflow: Workflow) -> None:
    assert workflow.report["reconciliation"]["status"] == "matched"
    assert workflow.ingest["new_count"] == workflow.ingest["message_count"] > 0

    again = _upload(workflow.client, workflow.content)
    assert again["batch_id"] == workflow.batch_id
    assert again["new_count"] == 0
    _run_pipeline(workflow.client, workflow.batch_id)
    report = _get(workflow.client, "/api/quality/report", batch_id=workflow.batch_id)
    assert report == workflow.report


def test_evaluation_report_passes_for_every_event_type(workflow: Workflow) -> None:
    report = _get(workflow.client, "/api/evaluation/report", batch_id=workflow.batch_id)

    assert (report["status"], report["seed"]) == ("available", _SEED)
    assert {s["event_type"] for s in report["scores"]} == _EVALUATED_TYPES
    assert all(score["passed"] for score in report["scores"]), report["scores"]
    assert report["untraceable_events"] == 0


def test_every_event_traces_back_to_an_uploaded_payload(workflow: Workflow) -> None:
    # raw_id 的序號即上傳檔的行號（自 1 起），逐筆比對才能抓出指到別行原文的錯接
    payloads = {
        f"{workflow.batch_id}:{number:06d}": json.loads(line)["payload"]
        for number, line in enumerate(workflow.content.splitlines(), 1)
    }
    events = _events(workflow.client)
    assert {event["event_type"] for event in events} == _PRODUCED_TYPES

    for event in events:
        detail = _get(workflow.client, f"/api/events/{event['event_id']}")
        subjects = [c for c in detail["correlations"] if c["role"] == "subject"]
        assert subjects, event["event_id"]
        for subject in subjects:
            for trace in (subject["anchor"], subject["matched"]):
                if trace is not None:
                    assert trace["raw_payload"] == payloads[trace["raw_id"]]


def test_disposition_is_audited_and_survives_a_rerun(workflow: Workflow) -> None:
    client = workflow.client
    target = _events(client, type="dark_target", status="pending")[0]
    url = f"/api/events/{target['event_id']}"
    pending = _get(client, "/api/dashboard/summary")["events_pending"]

    response = client.post(
        f"{url}/disposition",
        json={
            "status": "confirmed",
            "expected_status": "pending",
            "operator_role": "duty_operator",
            "note": "端到端測試",
        },
    )
    assert response.status_code == 201, response.text
    record = response.json()["disposition"]
    assert record["previous_status"] == "pending"
    assert record["new_status"] == "confirmed"
    assert record["operator_role"] == "duty_operator"
    assert record["note"] == "端到端測試"

    assert _get(client, url)["dispositions"] == [record]
    assert _get(client, "/api/dashboard/summary")["events_pending"] == pending - 1

    _run_pipeline(client, workflow.batch_id)
    detail = _get(client, url)
    assert detail["is_current"] is True
    assert detail["status"] == "confirmed"
    assert detail["dispositions"] == [record]
    assert _get(client, "/api/dashboard/summary")["events_pending"] == pending - 1


def test_remaining_read_endpoints_return_data(workflow: Workflow) -> None:
    client = workflow.client
    assert _get(client, "/healthz") == {"status": "ok"}

    for path in (
        "/api/pipeline/runs",
        "/api/vessels",
        "/api/detections",
        "/api/stations",
        "/api/models",
        "/api/quarantine",
    ):
        assert _get(client, path)["items"], path

    mmsi = _get(client, "/api/vessels")["items"][0]["mmsi"]
    assert _get(client, f"/api/vessels/{mmsi}/track")["points"]

    summary = _get(client, "/api/dashboard/summary")
    assert summary["vessels_total"] > 0
    assert summary["stations"]["total"] > 0
    assert summary["quality"]["score"] is not None
    assert summary["event_trend"]
