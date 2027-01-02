"""M5 本體層、航跡狀態機、可逆系譜稽核、API 與合成資料 AIS+RF 分群準確度測試。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.errors import ApiError
from api.ontology import (
    evaluate_track_grouping_accuracy,
    get_track_detail,
    get_track_timeline,
    merge_tracks,
    repository,
    revert_lineage_event,
    split_track,
    sync_batch_ontology,
    transition_track_status,
)
from api.ontology.builder import _extract_provenance
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch, parse_batch
from api.pipeline.runner import run_pipeline
from api.tests.factories import ais, heartbeat, make_batch, message, rf
from simulator.output import serialize_raw
from simulator.scenario import build_scenario
from simulator.timefmt import format_received

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T02:00:00.000Z"


def _rich_batch(directory: Path, name: str = "ontology.jsonl") -> RawBatch:
    """含 A 階段來源欄位 AIS、匹配與未匹配 RF、暗目標事件與站台心跳之測試批次。"""
    ais_payload_1 = ais(
        mmsi="999000101",
        timestamp="2026-01-01T00:00:00Z",
        lat=24.100,
        lon=120.100,
        sog=10.0,
        cog=90.0,
        station_id="FIN-HEL-1",
    ) | {
        "ais_source": "digitraffic",
        "station": "FIN-HEL-1",
        "position_at": "2026-01-01T00:00:00Z",
        "age_s": 12.5,
    }
    ais_payload_2 = ais(
        mmsi="999000101",
        timestamp="2026-01-01T00:05:00Z",
        lat=24.105,
        lon=120.110,
        sog=10.0,
        cog=90.0,
        station_id="FIN-HEL-1",
    ) | {
        "ais_source": "digitraffic",
        "station": "FIN-HEL-1",
        "position_at": "2026-01-01T00:05:00Z",
        "age_s": 8.0,
    }
    ais_other = ais(
        mmsi="999000202",
        timestamp="2026-01-01T00:05:00Z",
        lat=24.500,
        lon=120.500,
        sog=8.0,
        cog=180.0,
        station_id="ST-2",
    )
    rf_matched = rf(
        event_id="RF-MATCH-1",
        timestamp="2026-01-01T00:02:00Z",
        station_id="ST-1",
        lat=24.102,
        lon=120.104,
        estimated_lat=24.102,
        estimated_lon=120.104,
        signal_strength_dbm=-72.0,
        fingerprint_id="FP-1001",
    )
    rf_dark = rf(
        event_id="RF-DARK-1",
        timestamp="2026-01-01T00:10:00Z",
        station_id="ST-3",
        estimated_lat=25.500,
        estimated_lon=121.800,
        signal_strength_dbm=-68.0,
        fingerprint_id="FP-9001",
    )
    hb = heartbeat(station_id="FIN-HEL-1", timestamp="2026-01-01T00:05:00Z", status="online")
    return make_batch(
        directory,
        [
            message("ais", ais_payload_1, _RECEIVED),
            message("ais", ais_payload_2, _RECEIVED),
            message("ais", ais_other, _RECEIVED),
            message("rf", rf_matched, _RECEIVED),
            message("rf", rf_dark, _RECEIVED),
            message("heartbeat", hb, _RECEIVED),
        ],
        name,
    )


def _ontology_counts(database: Database) -> dict[str, int]:
    tables = (
        "emitters",
        "ontology_stations",
        "detections",
        "tracks",
        "track_lineage_events",
        "track_associations",
        "assets",
        "tasks",
    )
    return {
        name: int(database.fetch_all(f"SELECT COUNT(*) AS total FROM {name}")[0]["total"])
        for name in tables
    }


def _find_track_by_mmsi(database: Database, mmsi: str) -> str:
    rows = database.fetch_all(
        "SELECT track_id FROM tracks WHERE vessel_mmsi = ?", (mmsi,)
    )
    assert len(rows) == 1
    return str(rows[0]["track_id"])


def test_track_lineage_events_is_append_only(database: Database, tmp_path: Path) -> None:
    batch = _rich_batch(tmp_path)
    run_pipeline(database, batch, CONFIG)
    sync_batch_ontology(database, batch.batch_id, reference_now="2026-01-01T00:15:00Z")

    row = database.fetch_all("SELECT lineage_id FROM track_lineage_events LIMIT 1")[0]
    lineage_id = str(row["lineage_id"])
    expected_error = (
        sqlite3.IntegrityError if database.dialect == "sqlite" else psycopg.errors.RaiseException
    )

    with pytest.raises(expected_error):
        database.execute(
            "UPDATE track_lineage_events SET reason = 'tampered' WHERE lineage_id = ?",
            (lineage_id,),
        )
    with pytest.raises(expected_error):
        database.execute(
            "DELETE FROM track_lineage_events WHERE lineage_id = ?",
            (lineage_id,),
        )


def test_sync_is_idempotent_and_preserves_provenance(
    database: Database, tmp_path: Path
) -> None:
    batch = _rich_batch(tmp_path)
    run_pipeline(database, batch, CONFIG)

    first = sync_batch_ontology(database, batch.batch_id, reference_now="2026-01-01T00:15:00Z")
    counts_after_first = _ontology_counts(database)
    second = sync_batch_ontology(database, batch.batch_id, reference_now="2026-01-01T00:15:00Z")
    counts_after_second = _ontology_counts(database)

    assert first.detections_created == 5
    assert first.emitters_created == 2
    assert first.stations_upserted == 1
    assert first.associations_created == 1
    assert first.events_linked >= 1

    assert second.detections_created == 0
    assert second.tracks_created == 0
    assert second.tracks_updated == 0
    assert second.associations_created == 0
    assert second.events_linked == 0
    assert counts_after_second == counts_after_first

    # 驗證 A 階段來源欄位完整保留
    ais_dets = database.fetch_all(
        "SELECT source, station, position_at, age_s FROM detections"
        " WHERE mmsi = '999000101' AND emitter_id IS NULL ORDER BY position_at_ms ASC"
    )
    assert len(ais_dets) == 2
    assert ais_dets[0]["source"] == "digitraffic"
    assert ais_dets[0]["station"] == "FIN-HEL-1"
    assert ais_dets[0]["position_at"] == "2026-01-01T00:00:00Z"
    assert ais_dets[0]["age_s"] == pytest.approx(12.5)
    assert ais_dets[1]["age_s"] == pytest.approx(8.0)

    # 驗證舊批次缺乏 age_s 時改由 reference_now 推算（沿用平台毫秒時間格式）
    rf_dark = database.fetch_all(
        "SELECT source, station, position_at, age_s FROM detections"
        " WHERE station = 'ST-3'"
    )[0]
    assert rf_dark["source"] == "rf"
    assert rf_dark["position_at"] == "2026-01-01T00:10:00.000Z"
    assert rf_dark["age_s"] == pytest.approx(300.0)


def test_track_state_machine_and_invalid_transition_rejected(
    database: Database, tmp_path: Path
) -> None:
    batch = _rich_batch(tmp_path)
    run_pipeline(database, batch, CONFIG)
    sync_batch_ontology(database, batch.batch_id)

    track_id = _find_track_by_mmsi(database, "999000202")
    initial = get_track_detail(database, track_id).track
    assert initial.status == "tentative"

    confirmed, _ = transition_track_status(
        database, track_id, "confirmed", actor="operator:a", reason="verified visual"
    )
    assert confirmed.status == "confirmed"

    coasting, _ = transition_track_status(
        database, track_id, "coasting", actor="operator:a", reason="temporary silence"
    )
    assert coasting.status == "coasting"

    reconfirmed, _ = transition_track_status(
        database, track_id, "confirmed", actor="operator:a", reason="signal resumed"
    )
    assert reconfirmed.status == "confirmed"

    closed, close_lineage = transition_track_status(
        database, track_id, "closed", actor="operator:a", reason="left coverage"
    )
    assert closed.status == "closed"
    assert close_lineage.event_kind == "close"

    # closed 為終態，禁止直接轉移回 confirmed
    with pytest.raises(ApiError) as exc_info:
        transition_track_status(
            database, track_id, "confirmed", actor="operator:a", reason="should fail"
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "invalid_track_transition"

    # 僅能透過 revert 還原至關閉前狀態
    revert_lineage_event(
        database, close_lineage.lineage_id, actor="supervisor:b", reason="reopen track"
    )
    assert get_track_detail(database, track_id).track.status == "confirmed"


def test_merge_and_revert_preserve_original_track_id(
    database: Database, tmp_path: Path
) -> None:
    batch = _rich_batch(tmp_path)
    run_pipeline(database, batch, CONFIG)
    sync_batch_ontology(database, batch.batch_id)

    primary_id = _find_track_by_mmsi(database, "999000101")
    secondary_id = _find_track_by_mmsi(database, "999000202")
    before_sec_dets = get_track_detail(database, secondary_id).detections
    assert len(before_sec_dets) == 1
    moved_det_id = before_sec_dets[0].detection_id

    primary_after, secondary_after, merge_lin = merge_tracks(
        database,
        primary_id,
        secondary_id,
        actor="operator:merge",
        reason="confirmed same vessel",
    )
    assert primary_after.detection_count == 4
    assert secondary_after.status == "closed"
    assert secondary_after.merged_into_track_id == primary_id
    assert merge_lin.event_kind == "merge"

    # original_track_id 永不被覆寫
    det_row = database.fetch_all(
        "SELECT original_track_id, current_track_id FROM detections WHERE detection_id = ?",
        (moved_det_id,),
    )[0]
    assert det_row["original_track_id"] == secondary_id
    assert det_row["current_track_id"] == primary_id

    # 自我合併與合併已關閉航跡皆須拒絕
    with pytest.raises(ApiError) as self_err:
        merge_tracks(database, primary_id, primary_id, actor="op", reason="bad")
    assert self_err.value.status_code == 422
    with pytest.raises(ApiError) as closed_err:
        merge_tracks(database, primary_id, secondary_id, actor="op", reason="again")
    assert closed_err.value.code == "ontology_conflict"

    # 完整無損還原
    reverted = revert_lineage_event(
        database, merge_lin.lineage_id, actor="supervisor:revert", reason="wrong merge"
    )
    assert reverted.event_kind == "revert"
    assert reverted.reverted_lineage_id == merge_lin.lineage_id

    restored_primary = get_track_detail(database, primary_id).track
    restored_secondary = get_track_detail(database, secondary_id).track
    assert restored_primary.detection_count == 3
    assert restored_secondary.detection_count == 1
    assert restored_secondary.status == "tentative"
    assert restored_secondary.merged_into_track_id is None

    det_after_revert = database.fetch_all(
        "SELECT original_track_id, current_track_id FROM detections WHERE detection_id = ?",
        (moved_det_id,),
    )[0]
    assert det_after_revert["original_track_id"] == secondary_id
    assert det_after_revert["current_track_id"] == secondary_id

    # 重複還原必須拒絕
    with pytest.raises(ApiError) as dup_err:
        revert_lineage_event(database, merge_lin.lineage_id, actor="op", reason="dup")
    assert dup_err.value.code == "ontology_conflict"


def test_split_and_revert_restore_track_and_close_orphan(
    database: Database, tmp_path: Path
) -> None:
    batch = _rich_batch(tmp_path)
    run_pipeline(database, batch, CONFIG)
    sync_batch_ontology(database, batch.batch_id)

    track_id = _find_track_by_mmsi(database, "999000101")
    dets = get_track_detail(database, track_id).detections
    assert len(dets) == 3

    # 拒絕空清單與全部移出
    with pytest.raises(ApiError) as empty_err:
        split_track(database, track_id, [], actor="op", reason="empty")
    assert empty_err.value.status_code == 422

    with pytest.raises(ApiError) as full_err:
        split_track(
            database, track_id, [d.detection_id for d in dets], actor="op", reason="all"
        )
    assert full_err.value.status_code == 422

    selected_id = dets[-1].detection_id
    src_after, new_after, split_lin = split_track(
        database,
        track_id,
        [selected_id],
        actor="operator:split",
        reason="separate emitter drift",
    )
    assert src_after.detection_count == 2
    assert new_after.detection_count == 1
    assert new_after.status == "tentative"

    # original_track_id 不變
    moved_row = database.fetch_all(
        "SELECT original_track_id, current_track_id FROM detections WHERE detection_id = ?",
        (selected_id,),
    )[0]
    assert moved_row["original_track_id"] == track_id
    assert moved_row["current_track_id"] == new_after.track_id

    # 還原拆分：原航跡回復 3 筆，新航跡標記 closed（保留完整歷史，不做 DELETE）
    revert_lineage_event(
        database, split_lin.lineage_id, actor="supervisor:s", reason="undo split"
    )
    assert get_track_detail(database, track_id).track.detection_count == 3
    orphan = get_track_detail(database, new_after.track_id).track
    assert orphan.status == "closed"
    assert orphan.detection_count == 0
    assert orphan.merged_into_track_id == track_id


def test_association_decision_and_timeline_provenance(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _rich_batch(tmp_path)
    run_pipeline(database, batch, CONFIG)

    sync_resp = client.post(
        "/api/ontology/sync",
        json={"batch_id": batch.batch_id, "reference_now": "2026-01-01T00:15:00Z"},
    )
    assert sync_resp.status_code == 200, sync_resp.text
    assert sync_resp.json()["associations_created"] == 1

    assoc_list = client.get("/api/ontology/associations", params={"status": "suggested"})
    assert assoc_list.status_code == 200
    assert assoc_list.json()["total"] == 1
    assoc_id = assoc_list.json()["items"][0]["association_id"]

    decided = client.post(
        f"/api/ontology/associations/{assoc_id}/decision",
        json={
            "decision": "confirmed",
            "actor": "operator:analyst",
            "reason": "matched time/space and VHF fingerprint",
        },
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "confirmed"
    assert decided.json()["decided_by"] == "operator:analyst"
    assert decided.json()["evidence"]["source"] == "rf"

    # 重複決策拒絕
    dup = client.post(
        f"/api/ontology/associations/{assoc_id}/decision",
        json={
            "decision": "rejected",
            "actor": "operator:analyst",
            "reason": "flip",
        },
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "ontology_conflict"

    # 驗證寫入不可變 association_decision 系譜事件且拒絕 revert
    decision_rows = database.fetch_all(
        "SELECT lineage_id, event_kind, actor, previous_snapshot_json, new_snapshot_json"
        " FROM track_lineage_events WHERE event_kind = 'association_decision'"
    )
    assert len(decision_rows) == 1
    assert decision_rows[0]["actor"] == "operator:analyst"
    prev_snap = json.loads(str(decision_rows[0]["previous_snapshot_json"]))
    new_snap = json.loads(str(decision_rows[0]["new_snapshot_json"]))
    assert prev_snap["associations"][assoc_id]["status"] == "suggested"
    assert new_snap["associations"][assoc_id]["status"] == "confirmed"
    revert_decision = client.post(
        f"/api/ontology/lineage/{decision_rows[0]['lineage_id']}/revert",
        json={"actor": "supervisor:s", "reason": "cannot revert decision"},
    )
    assert revert_decision.status_code == 409
    assert revert_decision.json()["error"]["code"] == "ontology_conflict"

    # 檢查證據時間軸
    track_id = _find_track_by_mmsi(database, "999000101")
    timeline_resp = client.get(f"/api/ontology/tracks/{track_id}/timeline")
    assert timeline_resp.status_code == 200, timeline_resp.text
    items = timeline_resp.json()["items"]
    assert {item["entry_kind"] for item in items} >= {"detection", "lineage", "association"}
    det_entries = [item for item in items if item["entry_kind"] == "detection"]
    assert any(
        e["source"] == "digitraffic"
        and e["station"] == "FIN-HEL-1"
        and e["position_at"] == "2026-01-01T00:00:00Z"
        and e["age_s"] == pytest.approx(12.5)
        and isinstance(e["details"]["raw_id"], str)
        for e in det_entries
    )
    assert get_track_timeline(database, track_id)

    # 驗證 emitters / assets / tracks API 與錯誤碼
    assert client.get("/api/ontology/emitters").json()["total"] == 2
    assert client.get("/api/ontology/assets").json()["total"] == 0
    assert client.get("/api/ontology/tracks/trk-0000000000000000").status_code == 404
    assert (
        client.post(
            "/api/ontology/lineage/lin-0000000000000000/revert",
            json={"actor": "op", "reason": "missing"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/ontology/associations/asc-0000000000000000/decision",
            json={"decision": "confirmed", "actor": "op", "reason": "missing"},
        ).status_code
        == 404
    )
    # 確認事件連結至航跡且既有 /api/events 不受影響
    events_resp = client.get("/api/events")
    assert events_resp.status_code == 200
    assert events_resp.json()["total"] >= 1


def test_synthetic_seed_42_ais_rf_track_grouping_accuracy(
    database: Database,
) -> None:
    """量化評估合成資料（seed=42）之同船 AIS+RF 航跡分群準確度（明確標示為合成資料）。"""
    scenario = build_scenario(42)
    raw_bytes = serialize_raw(scenario.messages)
    batch = parse_batch(raw_bytes, "seed-42.jsonl")

    # 由模擬器標籤建立確定性的 (source, received_at, payload) -> true_entity_id 對照
    emitter_lookup: dict[tuple[str, str, str], str] = {}
    for msg in scenario.messages:
        if msg.source not in ("ais", "rf") or not msg.emitter:
            continue
        for delay in (0, *msg.copy_delays_ms):
            key = (msg.source, format_received(msg.received_ms + delay), msg.text)
            emitter_lookup[key] = msg.emitter

    run_pipeline(database, batch, CONFIG)
    sync_result = sync_batch_ontology(database, batch.batch_id)
    assert sync_result.detections_created > 0

    raw_rows = database.fetch_all(
        "SELECT raw_id, source, received_at, payload FROM raw_messages WHERE batch_id = ?",
        (batch.batch_id,),
    )
    ground_truth: dict[str, str] = {}
    for row in raw_rows:
        key = (str(row["source"]), str(row["received_at"]), str(row["payload"]))
        if key in emitter_lookup:
            ground_truth[str(row["raw_id"])] = emitter_lookup[key]

    metrics = evaluate_track_grouping_accuracy(
        database,
        batch_id=batch.batch_id,
        ground_truth_detections=ground_truth,
    )
    assert metrics.is_synthetic is True
    assert "合成" in metrics.note
    assert metrics.total_detections > 0
    assert metrics.total_true_entities > 0

    report_line = json.dumps(
        {
            "dataset": "synthetic_seed_42",
            "is_synthetic": metrics.is_synthetic,
            "total_detections": metrics.total_detections,
            "total_true_entities": metrics.total_true_entities,
            "total_predicted_tracks": metrics.total_predicted_tracks,
            "purity": metrics.purity,
            "pair_precision": metrics.pair_precision,
            "pair_recall": metrics.pair_recall,
            "pair_f1": metrics.pair_f1,
            "misattributed_sample_count": len(metrics.misattributed_samples),
        },
        ensure_ascii=False,
    )
    print(f"\n[SYNTHETIC TRACK GROUPING REPORT] {report_line}")

    assert metrics.purity >= 0.90
    assert metrics.pair_precision >= 0.90
    assert metrics.pair_recall >= 0.90
    assert metrics.pair_f1 >= 0.90


def test_lifo_revert_and_out_of_order_rejection(
    database: Database, tmp_path: Path
) -> None:
    batch = _rich_batch(tmp_path)
    run_pipeline(database, batch, CONFIG)
    sync_batch_ontology(database, batch.batch_id)

    primary_id = _find_track_by_mmsi(database, "999000101")
    secondary_id = _find_track_by_mmsi(database, "999000202")
    moved_from_secondary = get_track_detail(database, secondary_id).detections[0].detection_id

    _, _, merge_lin = merge_tracks(
        database, primary_id, secondary_id, actor="op:1", reason="step 1 merge"
    )
    _, split_track_after, split_lin = split_track(
        database, primary_id, [moved_from_secondary], actor="op:2", reason="step 2 split"
    )

    # 亂序還原 merge 必須被拒絕（split 尚未復原）
    with pytest.raises(ApiError) as out_of_order:
        revert_lineage_event(
            database, merge_lin.lineage_id, actor="sup:1", reason="out of order"
        )
    assert out_of_order.value.status_code == 409
    assert out_of_order.value.code == "ontology_conflict"

    # 依 LIFO 順序還原（先 split 再 merge）必須成功
    revert_lineage_event(
        database, split_lin.lineage_id, actor="sup:1", reason="revert step 2"
    )
    revert_lineage_event(
        database, merge_lin.lineage_id, actor="sup:1", reason="revert step 1"
    )
    assert get_track_detail(database, primary_id).track.detection_count == 3
    assert get_track_detail(database, secondary_id).track.status == "tentative"
    assert get_track_detail(database, secondary_id).track.detection_count == 1
    assert get_track_detail(database, split_track_after.track_id).track.status == "closed"


def test_split_clears_stale_emitter_id_on_source_track(
    database: Database, tmp_path: Path
) -> None:
    batch = _rich_batch(tmp_path)
    run_pipeline(database, batch, CONFIG)
    sync_batch_ontology(database, batch.batch_id)

    track_id = _find_track_by_mmsi(database, "999000101")
    detail = get_track_detail(database, track_id)
    assert detail.track.emitter_id is not None
    rf_det_ids = [d.detection_id for d in detail.detections if d.emitter_id is not None]
    assert len(rf_det_ids) == 1

    src_after, new_after, _ = split_track(
        database, track_id, rf_det_ids, actor="op:split", reason="separate rf emitter"
    )
    assert src_after.emitter_id is None
    assert src_after.vessel_mmsi == "999000101"
    assert new_after.emitter_id == detail.track.emitter_id


def test_timeline_sorts_chronologically_across_iso_formats(
    database: Database, tmp_path: Path
) -> None:
    ais_z = ais(
        mmsi="999000303",
        timestamp="2026-01-01T00:00:00Z",
        lat=24.100,
        lon=120.100,
        station_id="ST-Z",
    ) | {
        "ais_source": "synthetic",
        "station": "ST-Z",
        "position_at": "2026-01-01T00:00:00Z",
    }
    ais_ms = ais(
        mmsi="999000303",
        timestamp="2026-01-01T00:00:01Z",
        lat=24.101,
        lon=120.101,
        station_id="ST-MS",
    ) | {
        "ais_source": "synthetic",
        "station": "ST-MS",
        "position_at": "2026-01-01T00:00:00.500Z",
    }
    ais_tz = ais(
        mmsi="999000303",
        timestamp="2026-01-01T00:00:02Z",
        lat=24.102,
        lon=120.102,
        station_id="ST-TZ",
    ) | {
        "ais_source": "synthetic",
        "station": "ST-TZ",
        "position_at": "2026-01-01T08:00:00+08:00",
    }
    batch = make_batch(
        tmp_path,
        [
            message("ais", ais_ms, _RECEIVED),
            message("ais", ais_z, _RECEIVED),
            message("ais", ais_tz, _RECEIVED),
        ],
        "chrono.jsonl",
    )
    run_pipeline(database, batch, CONFIG)
    sync_batch_ontology(database, batch.batch_id)

    track_id = _find_track_by_mmsi(database, "999000303")
    det_times = [e.timestamp for e in get_track_timeline(database, track_id) if e.entry_kind == "detection"]
    assert det_times.index("2026-01-01T00:00:00Z") < det_times.index("2026-01-01T00:00:00.500Z")
    assert det_times.index("2026-01-01T08:00:00+08:00") < det_times.index("2026-01-01T00:00:00.500Z")


def test_http_endpoints_full_lifecycle_and_validation(
    client: TestClient, database: Database, tmp_path: Path
) -> None:
    batch = _rich_batch(tmp_path)
    run_pipeline(database, batch, CONFIG)

    # 拒絕空白 actor
    assert (
        client.post(
            "/api/ontology/sync",
            json={"batch_id": batch.batch_id, "actor": "   "},
        ).status_code
        == 422
    )
    # 拒絕未定義欄位 (extra="forbid")
    assert (
        client.post(
            "/api/ontology/sync",
            json={"batch_id": batch.batch_id, "unexpected": True},
        ).status_code
        == 422
    )
    # 拒絕 NUL / 落單 surrogate
    assert (
        client.post(
            "/api/ontology/sync",
            json={"batch_id": batch.batch_id, "actor": "bad\x00actor"},
        ).status_code
        == 422
    )
    assert client.post("/api/ontology/sync", json={"batch_id": batch.batch_id}).status_code == 200

    # 分頁邊界驗證
    assert client.get("/api/ontology/tracks", params={"limit": 0}).status_code == 422
    assert client.get("/api/ontology/tracks", params={"limit": 1001}).status_code == 422
    assert client.get("/api/ontology/tracks", params={"offset": -1}).status_code == 422

    tracks_resp = client.get("/api/ontology/tracks")
    assert tracks_resp.status_code == 200
    assert tracks_resp.json()["total"] >= 3

    primary_id = _find_track_by_mmsi(database, "999000101")
    secondary_id = _find_track_by_mmsi(database, "999000202")
    detail_resp = client.get(f"/api/ontology/tracks/{primary_id}")
    assert detail_resp.status_code == 200
    assert len(detail_resp.json()["detections"]) == 3

    # 空白 reason 與錯誤 detection_id 格式驗證
    assert (
        client.post(
            f"/api/ontology/tracks/{secondary_id}/status",
            json={"new_status": "confirmed", "actor": "op", "reason": "   "},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/ontology/tracks/{primary_id}/split",
            json={"detection_ids": ["bad-id"], "actor": "op", "reason": "invalid"},
        ).status_code
        == 422
    )

    # 狀態轉移 -> 合併 -> 還原合併 -> 拆分 -> 還原拆分（全 HTTP 200）
    status_resp = client.post(
        f"/api/ontology/tracks/{secondary_id}/status",
        json={"new_status": "confirmed", "actor": "op:api", "reason": "confirmed via api"},
    )
    assert status_resp.status_code == 200
    assert status_resp.json()["track"]["status"] == "confirmed"

    merge_resp = client.post(
        "/api/ontology/tracks/merge",
        json={
            "primary_track_id": primary_id,
            "secondary_track_id": secondary_id,
            "actor": "op:api",
            "reason": "merge via api",
        },
    )
    assert merge_resp.status_code == 200
    merge_lin_id = merge_resp.json()["lineage"]["lineage_id"]

    rev_merge = client.post(
        f"/api/ontology/lineage/{merge_lin_id}/revert",
        json={"actor": "sup:api", "reason": "revert merge via api"},
    )
    assert rev_merge.status_code == 200
    assert rev_merge.json()["event_kind"] == "revert"
    assert len(rev_merge.json()["previous_snapshot"]["tracks"]) == 2
    assert len(rev_merge.json()["new_snapshot"]["tracks"]) == 2

    det_id = detail_resp.json()["detections"][-1]["detection_id"]
    split_resp = client.post(
        f"/api/ontology/tracks/{primary_id}/split",
        json={"detection_ids": [det_id], "actor": "op:api", "reason": "split via api"},
    )
    assert split_resp.status_code == 200
    split_lin_id = split_resp.json()["lineage"]["lineage_id"]

    rev_split = client.post(
        f"/api/ontology/lineage/{split_lin_id}/revert",
        json={"actor": "sup:api", "reason": "revert split via api"},
    )
    assert rev_split.status_code == 200
    assert rev_split.json()["event_kind"] == "revert"


def test_nullable_linked_event_coords_and_non_finite_age() -> None:
    linked = repository.row_to_linked_event(
        {
            "event_id": "evt-0000000000000001",
            "event_type": "station_degraded",
            "status": "pending",
            "started_at": "2026-01-01T00:00:00.000Z",
            "ended_at": "2026-01-01T00:05:00.000Z",
            "lat": None,
            "lon": None,
            "confidence": None,
            "is_current": 1,
        }
    )
    assert linked.lat is None
    assert linked.lon is None

    _, _, _, age_s = _extract_provenance(
        raw_source="ais",
        raw_payload='{"ais_source":"digitraffic","age_s":NaN}',
        fallback_station="ST-1",
        event_time="2026-01-01T00:00:00.000Z",
        event_time_ms=1767225600000,
        reference_now_ms=1767225610000,
    )
    assert age_s == pytest.approx(10.0)
