import json
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch, RawMessage
from api.pipeline.runner import run_pipeline, run_single_stage
from api.pipeline.serve import serve_batch
from api.tests.factories import ais, heartbeat, make_batch, message, rf, table_counts

CONFIG = load_pipeline_config()
_RECEIVED = "2026-02-01T00:00:05.000Z"


def _ais(timestamp: str, **overrides: Any) -> RawMessage:
    return message("ais", ais(timestamp=timestamp, **overrides), _RECEIVED)


def _rf(event_id: str, timestamp: str, **overrides: Any) -> RawMessage:
    values = {"event_id": event_id, "timestamp": timestamp, "signal_strength_dbm": -70.0}
    return message("rf", rf(**(values | overrides)), _RECEIVED)


def _messages() -> list[RawMessage]:
    """一次中斷（佐證為同指紋且已關聯的偵測）、一個暗目標、一次跳變後返回。"""
    other = {"mmsi": "999000002", "sog": 0.0}
    return [
        _ais("2026-01-01T00:00:00Z", sog=0.0),
        _ais("2026-01-01T00:31:00Z", sog=0.0),
        _rf("RF-A", "2026-01-01T00:00:30Z", fingerprint_id="FP-1"),
        _rf("RF-B", "2026-01-01T00:01:00Z", fingerprint_id="FP-1"),
        _rf("RF-C", "2026-01-01T00:01:30Z", fingerprint_id="FP-1"),
        _rf("RF-DARK", "2026-01-01T05:00:00Z"),
        _ais("2026-01-01T02:00:00Z", lat=12.0, **other),
        _ais("2026-01-01T02:01:00Z", lat=13.0, **other),
        _ais("2026-01-01T02:02:00Z", lat=12.0, **other),
    ]


def _load(
    database: Database, directory: Path, messages: list[RawMessage], name: str = "a.jsonl"
) -> RawBatch:
    batch = make_batch(directory, messages, name)
    run_pipeline(database, batch, CONFIG)
    return batch


@pytest.fixture(scope="module")
def loaded(
    module_database: Database, tmp_path_factory: pytest.TempPathFactory
) -> RawBatch:
    return _load(module_database, tmp_path_factory.mktemp("events"), _messages())


@pytest.fixture
def reader(module_client: TestClient, loaded: RawBatch) -> TestClient:
    """已匯入 _messages() 的唯讀用戶端。"""
    return module_client


def _items(client: TestClient, **params: object) -> list[dict[str, Any]]:
    response = client.get("/api/events", params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] >= len(body["items"])
    return body["items"]


def _detail(client: TestClient, event_type: str) -> dict[str, Any]:
    (event,) = _items(client, type=event_type)
    response = client.get(f"/api/events/{event['event_id']}")
    assert response.status_code == 200, response.text
    return response.json()


def _payload(record: dict[str, Any], messages: list[RawMessage]) -> str:
    return messages[int(record["raw_id"].split(":")[1]) - 1].payload


@pytest.mark.parametrize(
    ("event_type", "keys"),
    [
        (
            "dark_target",
            {
                "signal_strength_dbm",
                "threshold_dbm",
                "gate_m",
                "candidate_count",
                "label",
                "probabilities",
                "model_name",
                "model_version",
            },
        ),
        ("ais_gap", {"duration_s", "threshold_s", "evidence"}),
        (
            "implausible_jump",
            {"implied_speed_kn", "speed_limit_kn", "distance_m", "elapsed_s"},
        ),
    ],
)
def test_detail_has_typed_details_and_original_payloads(
    reader: TestClient, event_type: str, keys: set[str]
) -> None:
    detail = _detail(reader, event_type)

    assert detail["details"]["kind"] == event_type
    assert set(detail["details"]) == keys | {"kind"}
    assert detail["dispositions"] == []
    assert detail["correlations"][0]["role"] == "subject"
    for correlation in detail["correlations"]:
        for record in (correlation["anchor"], correlation["matched"]):
            if record is not None:
                assert record["raw_payload"] == _payload(record, _messages())
                assert record["normalized_json"]
                assert record["lat"] is not None


def test_gap_detail_has_track_on_both_sides_and_scored_evidence(
    reader: TestClient, loaded: RawBatch
) -> None:
    detail = _detail(reader, "ais_gap")

    assert [(p["raw_id"], p["side"]) for p in detail["track_fragment"]] == [
        (f"{loaded.batch_id}:000001", "before"),
        (f"{loaded.batch_id}:000002", "after"),
    ]
    subject, *evidence = detail["correlations"]
    assert (subject["kind"], subject["components"]) == ("ais_track", [])
    assert [c["role"] for c in evidence] == ["evidence"] * 3
    assert [c["anchor"]["raw_id"] for c in evidence] == [
        f"{loaded.batch_id}:00000{seq}" for seq in (3, 4, 5)
    ]
    assert {e["basis"] for e in detail["details"]["evidence"]} == {"fingerprint"}
    for correlation in evidence:
        assert correlation["status"] == "matched"
        assert correlation["matched"]["source"] == "ais"
        assert correlation["anchor"]["position_uncertainty_m"] == 150.0
        components = {c["name"]: c for c in correlation["components"]}
        assert set(components) == {"spatial", "temporal", "fingerprint", "course"}
        assert components["spatial"]["weight"] == CONFIG.correlation.weight_spatial
        assert 0 <= components["temporal"]["value"] <= 1


def test_jump_and_dark_track_fragments(reader: TestClient, loaded: RawBatch) -> None:
    jump = _detail(reader, "implausible_jump")

    assert [(p["raw_id"], p["side"]) for p in jump["track_fragment"]] == [
        (f"{loaded.batch_id}:000007", "before"),
        (f"{loaded.batch_id}:000008", "after"),
    ]
    assert _detail(reader, "dark_target")["track_fragment"] == []


def test_list_is_newest_first_and_filters(reader: TestClient, loaded: RawBatch) -> None:
    everything = _items(reader)

    assert [e["event_type"] for e in everything] == [
        "dark_target",
        "implausible_jump",
        "ais_gap",
    ]
    assert _items(reader, status="pending", batch_id=loaded.batch_id) == everything
    assert _items(reader, status="confirmed") == []
    assert _items(reader, type="station_degraded") == []
    assert _items(reader, batch_id="batch-0000000000000000") == []
    page = reader.get("/api/events", params={"limit": 1, "offset": 1}).json()
    assert (page["items"], page["total"]) == ([everything[1]], 3)


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/api/events", {"status": "closed"}),
        ("/api/events", {"type": "other"}),
        ("/api/events", {"batch_id": "batch-1"}),
        ("/api/events", {"limit": 0}),
        ("/api/events", {"limit": 1001}),
        ("/api/events", {"offset": -1}),
        ("/api/events", {"offset": 2**64}),
        ("/api/events/evt-XYZ", {}),
    ],
)
def test_invalid_parameters(reader: TestClient, path: str, params: dict[str, Any]) -> None:
    response = reader.get(path, params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_unknown_event(reader: TestClient) -> None:
    response = reader.get("/api/events/evt-0000000000000000")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "event_not_found"


def test_batch_filter_means_batch_content(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    first = _load(database, tmp_path, _messages())
    extra = _ais("2026-01-01T09:00:00Z", mmsi="999000009")
    second = _load(database, tmp_path, [*_messages(), extra], "b.jsonl")
    unrelated = _load(database, tmp_path, [_rf("RF-X", "2026-02-01T00:00:00Z")], "c.jsonl")

    repeated = _items(client, batch_id=second.batch_id)

    assert repeated == _items(client, batch_id=first.batch_id)
    assert len(repeated) == 3
    assert {e["batch_id"] for e in repeated} == {first.batch_id}
    assert [e["batch_id"] for e in _items(client, batch_id=unrelated.batch_id)] == [
        unrelated.batch_id
    ]


def test_superseded_event_is_hidden_but_readable(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path, _messages())
    (dark,) = _items(client, type="dark_target")
    strict = replace(CONFIG, events=replace(CONFIG.events, dark_signal_threshold_dbm=-60.0))
    serve_batch(database, batch.batch_id, strict)

    assert _items(client, type="dark_target") == []
    (superseded,) = _items(client, type="dark_target", include_superseded=True)
    assert superseded == dark | {"is_current": False}
    response = client.get(f"/api/events/{dark['event_id']}")
    assert (response.status_code, response.json()["is_current"]) == (200, False)
    refused = client.post(
        f"/api/events/{dark['event_id']}/disposition",
        json={
            "status": "confirmed",
            "expected_status": "pending",
            "operator_role": "duty_operator",
        },
    )
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "event_not_current")
    assert client.get(f"/api/events/{dark['event_id']}").json()["dispositions"] == []


def test_detail_survives_positions_removed_from_typed_table(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path, _messages())
    database.execute("DELETE FROM ais_positions WHERE raw_id = ?", (f"{batch.batch_id}:000001",))

    detail = _detail(client, "ais_gap")

    assert [p["side"] for p in detail["track_fragment"]] == ["after"]
    removed = detail["correlations"][0]["matched"]
    assert (removed["lat"], removed["raw_payload"]) == (None, _messages()[0].payload)


def _dispose(client: TestClient, event_id: str) -> dict[str, Any]:
    response = client.post(
        f"/api/events/{event_id}/disposition",
        json={
            "status": "confirmed",
            "expected_status": "pending",
            "operator_role": "duty_operator",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["disposition"]


def _stored_snapshots(database: Database) -> list[str]:
    rows = database.fetch_all("SELECT evidence_json FROM event_dispositions ORDER BY seq")
    return [row["evidence_json"] for row in rows]


def test_gap_evidence_links_are_part_of_the_disposition_snapshot(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path, _messages())
    seen = _detail(client, "ais_gap")
    url = f"/api/events/{seen['event_id']}"
    record = _dispose(client, seen["event_id"])
    links = json.loads(record["evidence_json"])["links"]
    assert [link["role"] for link in links] == ["evidence"] * 3 + ["subject"]
    assert [link["correlation_id"] for link in links[:3]] == [
        f"rf:{batch.batch_id}:00000{seq}" for seq in (3, 4, 5)
    ]
    assert all(link["matched_raw_id"] and link["components"] for link in links[:3])

    for stage in ("enrich_correlate", "serve"):
        run_single_stage(database, stage, batch.batch_id, CONFIG)
    assert client.get(url).json()["dispositions"] == [record]

    # 只重跑關聯：事件列原封不動，僅佐證的信心值組成改變
    weights = replace(
        CONFIG.correlation,
        weight_spatial=CONFIG.correlation.weight_temporal,
        weight_temporal=CONFIG.correlation.weight_spatial,
    )
    assert weights != CONFIG.correlation
    before = client.get(url).json()
    run_single_stage(
        database, "enrich_correlate", batch.batch_id, replace(CONFIG, correlation=weights)
    )

    after = client.get(url).json()
    assert after["details"] == before["details"]
    assert after["correlations"] != before["correlations"]
    assert after["dispositions"] == [record | {"evidence_changed": True}]


def test_clock_correction_of_one_evidence_record_is_a_change(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    messages = _messages()
    # 第一筆佐證改由另一站台接收，只有它受該站台回報的 2 秒偏移影響
    messages[2] = _rf("RF-A", "2026-01-01T00:00:30Z", fingerprint_id="FP-1", station_id="ST-2")
    messages.append(
        message("heartbeat", heartbeat(station_id="ST-2", clock_offset_ms=2000), _RECEIVED)
    )
    batch = _load(database, tmp_path, messages)
    seen = _detail(client, "ais_gap")
    record = _dispose(client, seen["event_id"])
    stored = _stored_snapshots(database)

    # 偏移上限收緊後該心跳不再可信；只重跑 normalize，事件、關聯與軌跡都不重算
    strict = replace(CONFIG, clock_offset_max_ms=1000)
    run_single_stage(database, "normalize", batch.batch_id, strict)

    after = _detail(client, "ais_gap")
    anchor = after["correlations"][1]["anchor"]
    assert anchor["raw_id"] == f"{batch.batch_id}:000003"
    assert (anchor["clock_offset_ms"], anchor["event_time"]) == (0, "2026-01-01T00:00:30.000Z")
    assert after["dispositions"] == [record | {"evidence_changed": True}]
    assert _stored_snapshots(database) == stored
    # 還原該筆的校時結果後應與處置當下完全相同，證明沒有其他內容改變
    anchor.update(clock_offset_ms=2000, event_time="2026-01-01T00:00:28.000Z")
    assert after | {"dispositions": []} == seen | {"status": "confirmed"}


def test_snapshot_fetches_only_the_track_points_it_stores(
    client: TestClient, database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 中斷後同一船舶另有大量定位，遠超過事件前後各取的點數
    later = CONFIG.events.gap_track_points * 3
    history = [
        _ais(f"2026-01-01T00:{32 + i // 2:02d}:{i % 2 * 30:02d}Z", sog=0.0) for i in range(later)
    ]
    _load(database, tmp_path, [*_messages(), *history])
    seen = _detail(client, "ais_gap")
    fetched: list[str] = []
    fetch_all = database.fetch_all

    def spy(sql: str, params: Sequence[object] = ()) -> list[dict[str, Any]]:
        rows = fetch_all(sql, params)
        fetched.extend(r["record_raw_id"] for r in rows if r.get("section") == "track")
        return rows

    monkeypatch.setattr(database, "fetch_all", spy)

    record = _dispose(client, seen["event_id"])

    track = json.loads(record["evidence_json"])["track"]
    assert track == seen["track_fragment"]
    assert sorted(fetched) == sorted(point["raw_id"] for point in track)
    vessel = fetch_all("SELECT raw_id FROM ais_positions WHERE mmsi = ?", (seen["mmsi"],))
    assert len(vessel) > later > len(track)


def _outage(station_id: str) -> list[RawMessage]:
    statuses = ("online", "degraded", "offline", "degraded", "online")
    return [
        message(
            "heartbeat",
            heartbeat(
                station_id=station_id, timestamp=f"2026-01-01T00:0{minute}:00Z", status=status
            ),
            _RECEIVED,
        )
        for minute, status in enumerate(statuses)
    ]


# v1 快照的鍵固定於此，刻意不引用產品端常數：增刪鍵而未遞增版本時測試會失敗
_SNAPSHOT_EVENT_KEYS = {
    "event_type",
    "mmsi",
    "station_id",
    "started_at",
    "ended_at",
    "lat",
    "lon",
    "position_uncertainty_m",
    "confidence",
    "is_current",
}
_SNAPSHOT_KEYS = _SNAPSHOT_EVENT_KEYS | {"version", "details", "links", "records", "track"}
# 與明細回應同名同值的連結欄位
_SHARED_LINK_KEYS = {
    "correlation_id",
    "role",
    "kind",
    "status",
    "mmsi",
    "candidate_count",
    "time_delta_ms",
    "distance_m",
    "gate_m",
    "confidence",
    "confidence_level",
    "fingerprint_mmsi",
    "fingerprint_support",
    "fingerprint_share",
    "is_current",
}
_LINK_KEYS = _SHARED_LINK_KEYS | {"anchor_raw_id", "matched_raw_id", "components"}
_RECORD_KEYS = {
    "raw_id",
    "event_time",
    "clock_offset_ms",
    "late_arrival",
    "lat",
    "lon",
    "position_uncertainty_m",
}
_TRACK_KEYS = {"raw_id", "side", "event_time", "lat", "lon", "sog", "cog"}
_DETAIL_KEYS = {
    "dark_target": {
        "signal_strength_dbm",
        "threshold_dbm",
        "gate_m",
        "candidate_count",
        "label",
        "probabilities",
        "model_name",
        "model_version",
    },
    "ais_gap": {"duration_s", "threshold_s", "evidence"},
    "implausible_jump": {"implied_speed_kn", "speed_limit_kn", "distance_m", "elapsed_s"},
    "station_degraded": {
        "duration_s",
        "abnormal_heartbeats",
        "offline_heartbeats",
        "min_heartbeats",
        "max_buffered_records",
        "recovered",
    },
}


@pytest.mark.parametrize(
    ("event_type", "messages", "track_length"),
    [
        ("dark_target", _messages(), 0),
        ("ais_gap", _messages(), 2),
        ("implausible_jump", _messages(), 2),
        ("station_degraded", _outage("測站-01"), 0),
    ],
    ids=["dark_target", "ais_gap", "implausible_jump", "station_degraded"],
)
def test_snapshot_v1_holds_what_the_operator_saw(
    client: TestClient,
    database: Database,
    tmp_path: Path,
    event_type: str,
    messages: list[RawMessage],
    track_length: int,
) -> None:
    batch = _load(database, tmp_path, messages)
    seen = _detail(client, event_type)

    record = _dispose(client, seen["event_id"])

    snapshot = json.loads(record["evidence_json"])
    assert set(snapshot) == _SNAPSHOT_KEYS
    assert snapshot["version"] == 1
    assert {k: snapshot[k] for k in _SNAPSHOT_EVENT_KEYS} == {
        k: seen[k] for k in _SNAPSHOT_EVENT_KEYS
    }
    assert set(snapshot["details"]) == _DETAIL_KEYS[event_type]
    assert snapshot["details"] == {k: v for k, v in seen["details"].items() if k != "kind"}

    shown = {c["correlation_id"]: c for c in seen["correlations"]}
    assert sorted(link["correlation_id"] for link in snapshot["links"]) == sorted(shown)
    for link in snapshot["links"]:
        assert set(link) == _LINK_KEYS
        correlation = shown[link["correlation_id"]]
        assert {k: link[k] for k in _SHARED_LINK_KEYS} == {
            k: correlation[k] for k in _SHARED_LINK_KEYS
        }
        matched = correlation["matched"]
        assert link["anchor_raw_id"] == correlation["anchor"]["raw_id"]
        assert link["matched_raw_id"] == (None if matched is None else matched["raw_id"])
        assert link["components"] == {
            c["name"]: {"value": c["value"], "weight": c["weight"]}
            for c in correlation["components"]
        }

    traces = {
        trace["raw_id"]: {k: trace[k] for k in _RECORD_KEYS}
        for correlation in shown.values()
        for trace in (correlation["anchor"], correlation["matched"])
        if trace is not None
    }
    assert snapshot["records"] == [traces[raw_id] for raw_id in sorted(traces)]
    assert len(snapshot["track"]) == track_length
    assert all(set(point) == _TRACK_KEYS for point in snapshot["track"])
    assert snapshot["track"] == seen["track_fragment"]
    # 非 ASCII 字元照原樣儲存，稽核人員讀原文時不必解跳脫序列
    if event_type == "station_degraded":
        assert '"station_id":"測站-01"' in record["evidence_json"]

    run_pipeline(database, batch, CONFIG)

    assert _detail(client, event_type)["dispositions"] == [record]


def test_station_detail_traces_first_and_closing_heartbeats(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    messages = _outage("ST-01")
    _load(database, tmp_path, messages)

    detail = _detail(client, "station_degraded")

    assert (detail["station_id"], detail["mmsi"]) == ("ST-01", None)
    assert (detail["lat"], detail["lon"]) == (24.95, 121.92)
    assert detail["details"] == {
        "kind": "station_degraded",
        "duration_s": 180.0,
        "abnormal_heartbeats": 3,
        "offline_heartbeats": 1,
        "min_heartbeats": CONFIG.events.station_min_heartbeats,
        "max_buffered_records": 0,
        "recovered": True,
    }
    assert detail["track_fragment"] == []
    (correlation,) = detail["correlations"]
    assert (correlation["kind"], correlation["role"]) == ("station_heartbeat", "subject")
    assert correlation["anchor"]["raw_payload"] == messages[1].payload
    assert correlation["matched"]["raw_payload"] == messages[4].payload
    assert correlation["anchor"]["source"] == "heartbeat"


def test_unlisted_station_event_has_no_position(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    _load(database, tmp_path, _outage("ST-99"))

    (event,) = _items(client)

    assert (event["event_type"], event["station_id"]) == ("station_degraded", "ST-99")
    assert (event["lat"], event["lon"]) == (None, None)
    assert _detail(client, "station_degraded")["lat"] is None


def test_station_disposition_survives_pipeline_reruns(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _load(database, tmp_path, _outage("ST-01"))
    (event,) = _items(client)
    url = f"/api/events/{event['event_id']}"
    response = client.post(
        f"{url}/disposition",
        json={
            "status": "monitoring",
            "expected_status": "pending",
            "operator_role": "duty_operator",
        },
    )
    assert response.status_code == 201, response.text
    record = response.json()["disposition"]
    counts = table_counts(database)

    for stage in ("enrich_correlate", "serve"):
        run_single_stage(database, stage, batch.batch_id, CONFIG)
    run_pipeline(database, batch, CONFIG)

    detail = client.get(url).json()
    assert (detail["status"], detail["is_current"]) == ("monitoring", True)
    assert detail["dispositions"] == [record]
    assert table_counts(database) == counts
