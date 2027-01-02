import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api import dispositions
from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch
from api.pipeline.runner import run_pipeline
from api.pipeline.serve import serve_batch
from api.tests.factories import ais, make_batch, message, rf

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T06:00:05.000Z"


@pytest.fixture
def batch(database: Database, tmp_path: Path) -> RawBatch:
    """兩個暗目標事件。"""
    messages = [
        message("ais", ais(), _RECEIVED),
        *(
            message(
                "rf",
                rf(event_id=name, timestamp=timestamp, signal_strength_dbm=-70.0),
                _RECEIVED,
            )
            for name, timestamp in (
                ("RF-1", "2026-01-01T05:00:00Z"),
                ("RF-2", "2026-01-01T06:00:00Z"),
            )
        ),
    ]
    loaded = make_batch(tmp_path, messages)
    run_pipeline(database, loaded, CONFIG)
    return loaded


@pytest.fixture
def event_ids(client: TestClient, batch: RawBatch) -> list[str]:
    return [e["event_id"] for e in client.get("/api/events").json()["items"]]


def _body(status: str = "confirmed", expected: str = "pending", **extra: str) -> dict[str, str]:
    return {
        "status": status,
        "expected_status": expected,
        "operator_role": "duty_operator",
    } | extra


def _detail(client: TestClient, event_id: str) -> dict[str, Any]:
    return client.get(f"/api/events/{event_id}").json()


def _post(client: TestClient, event_id: str, body: dict[str, str]) -> tuple[int, Any]:
    response = client.post(f"/api/events/{event_id}/disposition", json=body)
    return response.status_code, response.json()


def _audit_count(database: Database) -> int:
    return database.fetch_all("SELECT COUNT(*) AS total FROM event_dispositions")[0]["total"]


def test_disposition_changes_status_and_appends_history(
    client: TestClient, database: Database, event_ids: list[str]
) -> None:
    event_id = event_ids[0]

    code, first = _post(client, event_id, _body(note="初步確認"))

    assert code == 201
    assert first["event"]["status"] == "confirmed"
    record = first["disposition"]
    assert (record["previous_status"], record["new_status"], record["note"]) == (
        "pending",
        "confirmed",
        "初步確認",
    )
    assert _detail(client, event_id)["dispositions"] == [record]
    assert _audit_count(database) == 1

    code, second = _post(client, event_id, _body("monitoring", "confirmed"))

    assert code == 201
    assert second["disposition"]["previous_status"] == "confirmed"
    assert second["disposition"]["note"] == ""
    detail = _detail(client, event_id)
    assert detail["status"] == "monitoring"
    assert detail["dispositions"] == [second["disposition"], record]
    assert _detail(client, event_ids[1])["dispositions"] == []


def test_history_follows_sequence_not_timestamp(
    client: TestClient, event_ids: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    times = iter(["2026-03-01T00:00:00.000Z", "2026-02-01T00:00:00.000Z"])
    monkeypatch.setattr(dispositions, "now_text", lambda: next(times))
    _post(client, event_ids[0], _body())
    _post(client, event_ids[0], _body("monitoring", "confirmed"))

    history = _detail(client, event_ids[0])["dispositions"]

    assert [r["new_status"] for r in history] == ["monitoring", "confirmed"]


def test_stale_expected_status_conflicts(
    client: TestClient, database: Database, event_ids: list[str]
) -> None:
    _post(client, event_ids[0], _body())

    code, body = _post(client, event_ids[0], _body("false_positive", "pending"))

    assert (code, body["error"]["code"]) == (409, "event_status_conflict")
    assert "confirmed" in body["error"]["message"]
    assert _detail(client, event_ids[0])["status"] == "confirmed"
    assert _audit_count(database) == 1


def test_failed_audit_insert_keeps_status(
    client: TestClient,
    database: Database,
    event_ids: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 重複的主鍵讓第二筆稽核紀錄在資料庫端寫入失敗
    monkeypatch.setattr(dispositions, "_new_disposition_id", lambda: "dsp-fixed")
    _post(client, event_ids[0], _body())

    response = client.post(f"/api/events/{event_ids[1]}/disposition", json=_body())

    assert response.status_code == 500
    assert _detail(client, event_ids[1])["status"] == "pending"
    assert _audit_count(database) == 1


@pytest.mark.parametrize(
    "body",
    [
        _body("pending"),
        _body("confirmed", "confirmed"),
        _body(operator_role="guest"),
        _body(expected="closed"),
        _body(note="a\x00b"),
        _body(note="\ud800"),
        _body(note="字" * 1001),
        {"status": "confirmed", "operator_role": "duty_operator"},
        # 未知欄位，含試圖自帶稽核內容者
        _body(comment="多餘欄位"),
        _body(evidence_json="{}"),
    ],
)
def test_invalid_request_writes_nothing(
    client: TestClient, database: Database, event_ids: list[str], body: dict[str, str]
) -> None:
    # 落單 surrogate 無法編碼成 UTF-8，須以 ASCII 跳脫序列送出
    response = client.post(
        f"/api/events/{event_ids[0]}/disposition",
        content=json.dumps(body),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert _detail(client, event_ids[0])["status"] == "pending"
    assert _audit_count(database) == 0


def test_note_at_the_limit_is_accepted(client: TestClient, event_ids: list[str]) -> None:
    code, body = _post(client, event_ids[0], _body(note="字" * 1000))

    assert (code, len(body["disposition"]["note"])) == (201, 1000)


def test_unknown_event(client: TestClient) -> None:
    code, body = _post(client, "evt-0000000000000000", _body())

    assert (code, body["error"]["code"]) == (404, "event_not_found")


def test_audit_records_are_immutable(
    client: TestClient, database: Database, event_ids: list[str]
) -> None:
    _post(client, event_ids[0], _body(note="原始"))
    statements = ["UPDATE event_dispositions SET note = 'x'", "DELETE FROM event_dispositions"]
    # SQLite 沒有 TRUNCATE
    if database.dialect == "postgresql":
        statements.append("TRUNCATE event_dispositions")

    for sql in statements:
        with pytest.raises(Exception, match="僅允許新增"):
            database.execute(sql)

    assert [r["note"] for r in _detail(client, event_ids[0])["dispositions"]] == ["原始"]


def test_sqlite_replace_cannot_rewrite_audit_records(
    client: TestClient, database: Database, event_ids: list[str]
) -> None:
    if database.dialect != "sqlite":
        pytest.skip("INSERT OR REPLACE 是 SQLite 語法")
    _post(client, event_ids[0], _body(note="原始"))
    (before,) = database.fetch_all("SELECT * FROM event_dispositions")
    changed = before | {"note": "x"}

    # REPLACE 隱含的刪除須開啟 recursive_triggers 才會觸發唯讀保護
    with pytest.raises(Exception, match="僅允許新增"):
        database.execute(
            f"INSERT OR REPLACE INTO event_dispositions ({', '.join(changed)})"
            f" VALUES ({', '.join('?' for _ in changed)})",
            tuple(changed.values()),
        )
    assert database.fetch_all("SELECT * FROM event_dispositions") == [before]


def test_pipeline_rerun_keeps_status_and_history(
    client: TestClient, database: Database, batch: RawBatch, event_ids: list[str]
) -> None:
    _post(client, event_ids[0], _body())
    before = _detail(client, event_ids[0])

    run_pipeline(database, batch, CONFIG)

    after = _detail(client, event_ids[0])
    assert (after["status"], after["is_current"]) == ("confirmed", True)
    assert after["dispositions"] == before["dispositions"]
    assert [r["evidence_changed"] for r in after["dispositions"]] == [False]
    assert _audit_count(database) == 1


def _stored_evidence(database: Database) -> list[str | None]:
    rows = database.fetch_all("SELECT evidence_json FROM event_dispositions ORDER BY seq")
    return [row["evidence_json"] for row in rows]


def test_disposition_stores_the_evidence_it_was_based_on(
    client: TestClient, database: Database, event_ids: list[str]
) -> None:
    seen = _detail(client, event_ids[0])

    _, result = _post(client, event_ids[0], _body())

    record = result["disposition"]
    assert record["evidence_changed"] is False
    assert _stored_evidence(database) == [record["evidence_json"]]
    evidence = json.loads(record["evidence_json"])
    assert (evidence["version"], evidence["confidence"]) == (1, seen["confidence"])
    assert evidence["details"]["signal_strength_dbm"] == -70.0


def test_rerun_that_changes_evidence_is_flagged_without_touching_the_snapshot(
    client: TestClient, database: Database, batch: RawBatch, event_ids: list[str]
) -> None:
    _post(client, event_ids[0], _body())
    stored = _stored_evidence(database)
    looser = replace(CONFIG, events=replace(CONFIG.events, dark_signal_threshold_dbm=-75.0))

    serve_batch(database, batch.batch_id, looser)

    detail = _detail(client, event_ids[0])
    assert detail["is_current"] is True
    assert detail["details"]["threshold_dbm"] == -75.0
    (record,) = detail["dispositions"]
    assert (record["evidence_changed"], record["evidence_json"]) == (True, stored[0])
    assert _stored_evidence(database) == stored

    # 之後的處置依新證據另存快照，舊紀錄維持「已變更」
    _, result = _post(client, event_ids[0], _body("monitoring", "confirmed"))
    assert result["disposition"]["evidence_changed"] is False
    history = _detail(client, event_ids[0])["dispositions"]
    assert [r["evidence_changed"] for r in history] == [False, True]


def test_event_no_longer_supported_counts_as_changed_evidence(
    client: TestClient, database: Database, batch: RawBatch, event_ids: list[str]
) -> None:
    _post(client, event_ids[0], _body())
    stored = _stored_evidence(database)
    strict = replace(CONFIG, events=replace(CONFIG.events, dark_signal_threshold_dbm=-60.0))

    serve_batch(database, batch.batch_id, strict)

    detail = _detail(client, event_ids[0])
    assert (detail["is_current"], detail["status"]) == (False, "confirmed")
    assert [r["evidence_changed"] for r in detail["dispositions"]] == [True]
    assert _stored_evidence(database) == stored

    serve_batch(database, batch.batch_id, CONFIG)

    restored = _detail(client, event_ids[0])
    assert restored["is_current"] is True
    assert [r["evidence_changed"] for r in restored["dispositions"]] == [False]


def _insert_earlier_record(
    database: Database, event_id: str, seq: int, evidence_json: str | None
) -> None:
    """直接寫入稽核列，模擬 API 之外寫下的快照。"""
    database.execute(
        "INSERT INTO event_dispositions (disposition_id, event_id, seq, previous_status,"
        " new_status, operator_role, note, disposed_at, evidence_json)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            f"dsp-old-{seq}",
            event_id,
            seq,
            "pending",
            "confirmed",
            "duty_operator",
            "",
            "2026-01-01T00:00:00.000Z",
            evidence_json,
        ),
    )


@pytest.mark.parametrize(
    ("alter", "changed"),
    [
        pytest.param(lambda s: s, False, id="only-formatting"),
        pytest.param(lambda s: s | {"lat": s["lat"] + 1e-12}, False, id="float-noise"),
        pytest.param(lambda s: s | {"lat": s["lat"] + 1e-5}, True, id="moved"),
        pytest.param(
            lambda s: s | {"details": s["details"] | {"signal_strength_dbm": -70}},
            False,
            id="integer-for-float",
        ),
        pytest.param(lambda s: s | {"is_current": 1}, True, id="number-for-boolean"),
        pytest.param(lambda s: s | {"records": []}, True, id="shorter-list"),
        pytest.param(
            lambda s: {k: v for k, v in s.items() if k != "lat"}, True, id="missing-key"
        ),
    ],
)
def test_comparison_is_on_parsed_content_with_float_tolerance(
    client: TestClient,
    database: Database,
    event_ids: list[str],
    alter: Callable[[dict[str, Any]], dict[str, Any]],
    changed: bool,
) -> None:
    _post(client, event_ids[0], _body())
    (stored,) = _stored_evidence(database)
    assert stored is not None
    # 預設分隔符含空白，字串必然與現行快照不同
    altered = json.dumps(alter(json.loads(stored)))
    assert altered != stored
    _insert_earlier_record(database, event_ids[0], 2, altered)

    history = _detail(client, event_ids[0])["dispositions"]

    assert [r["evidence_changed"] for r in history] == [changed, False]


@pytest.mark.parametrize("evidence_json", [None, '{"version":999}'])
def test_missing_or_unknown_snapshot_cannot_be_compared(
    client: TestClient, database: Database, event_ids: list[str], evidence_json: str | None
) -> None:
    # 升級前的紀錄沒有快照；較新版本寫下的快照此版本無法解讀
    _insert_earlier_record(database, event_ids[0], 1, evidence_json)

    (record,) = _detail(client, event_ids[0])["dispositions"]

    assert (record["evidence_json"], record["evidence_changed"]) == (evidence_json, None)
