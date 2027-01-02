"""M8 情境重播、分層評估、A/B 比較、即時 WebSocket、RBAC 稽核遮罩與備份還原測試。"""

from __future__ import annotations

import asyncio
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.replay import (
    MASKED_NOTE_PLACEHOLDER,
    RealtimeEventMessage,
    ReplayObservation,
    classify_freshness_layer,
    compute_layered_metrics,
    get_realtime_hub,
    mask_identifier,
    mask_note,
    run_ab_comparison,
    run_scenario_replay,
)
from api.replay.audit_masking import OPERATOR_NOTE_MAX_CHARS, SUMMARIZED_NOTE_SUFFIX
from api.workflow.coa import CoaWeights

_REPO_ROOT = Path(__file__).resolve().parents[3]
_BACKUP_SCRIPT = _REPO_ROOT / "scripts" / "db_backup.sh"
_RESTORE_SCRIPT = _REPO_ROOT / "scripts" / "db_restore.sh"


def test_scenario_replay_is_deterministic_and_honest() -> None:
    first = run_scenario_replay(seed=42, sample_count=120, fp_cost=1.0, fn_cost=2.0, use_ml=True)
    second = run_scenario_replay(seed=42, sample_count=120, fp_cost=1.0, fn_cost=2.0, use_ml=True)

    assert first.report_hash == second.report_hash
    assert first.overall_metrics == second.overall_metrics
    assert first.by_source == second.by_source
    assert first.by_freshness == second.by_freshness
    assert first.steps == second.steps
    assert first.report_markdown == second.report_markdown
    assert first.is_synthetic is True
    assert first.source == "synthetic"
    assert first.total_steps == len(first.steps)
    assert first.total_steps % 6 == 0
    assert {step.step_kind for step in first.steps} == {
        "detection",
        "fusion",
        "event",
        "disposition",
        "action_plan",
        "closure",
    }
    assert first.model_version in first.report_markdown
    assert first.feature_version in first.report_markdown
    assert "synthetic" in first.report_markdown
    assert "risk_threshold" in first.report_markdown
    assert "限制與誠實聲明" in first.report_markdown

    rule_report = run_scenario_replay(seed=42, sample_count=120, use_ml=False)
    assert rule_report.model_name == "rule_baseline"
    assert rule_report.report_hash != first.report_hash


def test_classify_freshness_layer_boundaries() -> None:
    assert classify_freshness_layer(0.0) == "live"
    assert classify_freshness_layer(900.0) == "live"
    assert classify_freshness_layer(900.1) == "stale"
    assert classify_freshness_layer(3600.0) == "stale"
    assert classify_freshness_layer(3600.1) == "expired"
    assert classify_freshness_layer(None) == "expired"
    assert classify_freshness_layer(-5.0) == "expired"


def test_layered_metrics_disallows_performance_claims_on_live_sources() -> None:
    observations = (
        ReplayObservation(
            obs_id="obs-syn-1",
            source_layer="synthetic",
            freshness_layer="live",
            data_mode="synthetic",
            source="synthetic",
            station="SYN-01",
            position_at="2026-01-01T00:00:00.000Z",
            age_s=60.0,
            actual_positive=True,
            predicted_positive=True,
            detection_latency_s=20.0,
            human_confirm_time_s=80.0,
            plan_proposed=True,
            plan_adopted=True,
            closure_time_s=400.0,
        ),
        ReplayObservation(
            obs_id="obs-live-1",
            source_layer="official_live",
            freshness_layer="live",
            data_mode="live",
            source="digitraffic",
            station="FI-01",
            position_at="2026-01-01T00:01:00.000Z",
            age_s=45.0,
            actual_positive=True,
            predicted_positive=True,
            detection_latency_s=15.0,
            human_confirm_time_s=60.0,
            plan_proposed=True,
            plan_adopted=False,
            closure_time_s=255.0,
        ),
        ReplayObservation(
            obs_id="obs-vol-1",
            source_layer="volunteer_live",
            freshness_layer="stale",
            data_mode="live",
            source="open_waters",
            station=None,
            position_at="2026-01-01T00:02:00.000Z",
            age_s=1500.0,
            actual_positive=False,
            predicted_positive=True,
            detection_latency_s=30.0,
            human_confirm_time_s=90.0,
            plan_proposed=False,
            plan_adopted=False,
            closure_time_s=None,
        ),
    )

    by_source = {m.layer_key: m for m in compute_layered_metrics(observations, layer_by="source")}
    assert by_source["synthetic"].performance_claim_allowed is True
    assert by_source["synthetic"].precision == 1.0
    assert by_source["synthetic"].recall == 1.0
    assert by_source["synthetic"].f1 == 1.0
    assert by_source["synthetic"].coa_adoption_rate == 1.0

    assert by_source["official_live"].performance_claim_allowed is False
    assert by_source["official_live"].precision == 0.0
    assert by_source["official_live"].recall == 0.0
    assert by_source["official_live"].f1 == 0.0
    assert by_source["official_live"].coa_adoption_rate == 0.0
    assert by_source["official_live"].sample_count == 1

    assert by_source["volunteer_live"].performance_claim_allowed is False
    assert by_source["volunteer_live"].precision == 0.0
    assert by_source["volunteer_live"].coa_adoption_rate is None

    by_freshness = {
        m.layer_key: m for m in compute_layered_metrics(observations, layer_by="freshness")
    }
    # live 層混有 official_live，因此亦不得宣稱偵測效能
    assert by_freshness["live"].performance_claim_allowed is False
    assert by_freshness["stale"].performance_claim_allowed is False

    by_both = compute_layered_metrics(observations, layer_by="source_and_freshness")
    keys = {m.layer_key for m in by_both}
    assert keys == {"synthetic:live", "official_live:live", "volunteer_live:stale"}


def test_ab_comparison_evaluates_all_three_dimensions() -> None:
    report = run_ab_comparison(
        seed=42,
        sample_count=120,
        threshold_a=0.30,
        threshold_b=0.70,
        coa_weights_a=CoaWeights(coverage_weight=0.70, speed_weight=0.10, cost_weight=0.05, risk_weight=0.15),
        coa_weights_b=CoaWeights(coverage_weight=0.05, speed_weight=0.25, cost_weight=0.55, risk_weight=0.15),
    )
    second = run_ab_comparison(
        seed=42,
        sample_count=120,
        threshold_a=0.30,
        threshold_b=0.70,
        coa_weights_a=CoaWeights(coverage_weight=0.70, speed_weight=0.10, cost_weight=0.05, risk_weight=0.15),
        coa_weights_b=CoaWeights(coverage_weight=0.05, speed_weight=0.25, cost_weight=0.55, risk_weight=0.15),
    )

    assert report == second
    assert report.is_synthetic is True
    assert len(report.variants) == 6
    kinds = [v.kind for v in report.variants]
    assert kinds.count("rule_vs_ml") == 2
    assert kinds.count("threshold") == 2
    assert kinds.count("coa_weights") == 2

    coa_variants = [v for v in report.variants if v.kind == "coa_weights"]
    assert coa_variants[0].top_action_type != coa_variants[1].top_action_type
    assert report.winner_by_f1 in {v.variant_name for v in report.variants}


def test_masking_helpers_edge_cases() -> None:
    assert mask_identifier("") == ""
    assert mask_identifier("x") == "*"
    assert mask_identifier("ab") == "a*"
    assert mask_identifier("alice.chen") == "a***n"

    exact_60 = "長" * OPERATOR_NOTE_MAX_CHARS
    over_60 = "長" * (OPERATOR_NOTE_MAX_CHARS + 5)

    assert mask_note(exact_60, "viewer") == MASKED_NOTE_PLACEHOLDER
    assert mask_note(exact_60, "operator") == exact_60
    assert mask_note(over_60, "operator") == f"{exact_60}{SUMMARIZED_NOTE_SUFFIX}"
    assert mask_note(over_60, "approver") == over_60
    assert mask_note(over_60, "admin") == over_60


def _seed_unified_audit_rows(database: Database) -> tuple[str, str]:
    long_reason = (
        "值班人員已與港務中心核對進出港申報紀錄，確認船位回報延遲係因岸基接收站例行維護所致，"
        "目前航跡連續性尚屬穩定，暫列為持續觀察追蹤事項並通知下班次覆核。"
    )
    ais_mode_reason = (
        "系統管理與值班團隊完成離線合成測試後，切換至即時資料模式進行連線檢驗，"
        "並確認介面已明確標示真實資料邊界、來源授權條款與無 RF 降級提示。"
    )
    with database.transaction():
        database.execute(
            "INSERT INTO workflow_audit_log "
            "(audit_id, case_id, plan_id, task_id, action, actor, actor_role, previous_status, new_status, reason, details_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "aud-0000000000000001",
                "cas-0000000000000001",
                None,
                None,
                "status_transition",
                "alice.chen",
                "operator",
                "new",
                "triaged",
                long_reason,
                "{}",
                "2026-01-01T06:00:00.000Z",
            ),
        )
        database.execute(
            "INSERT INTO track_lineage_events "
            "(lineage_id, event_kind, primary_track_id, secondary_track_id, detection_ids_json, "
            "previous_snapshot_json, new_snapshot_json, reverted_lineage_id, actor, reason, confidence, created_at, schema_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "lin-0000000000000001",
                "status_change",
                "trk-0000000000000001",
                None,
                "[]",
                "{}",
                "{}",
                None,
                "bob.lin",
                "人工覆核航跡確認",
                0.9,
                "2026-01-01T05:00:00.000Z",
                1,
            ),
        )
        database.execute(
            "INSERT INTO fusion_inference_records "
            "(inference_id, model_name, model_version, feature_version, mode, data_mode, rf_available, "
            "source, station, position_at, age_s, input_hash, risk_score, risk_level, threshold_used, "
            "confidence, performance_claim_allowed, explanation_json, inferred_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "inf-0000000000000001",
                "rule_baseline",
                "rule-1.0.0",
                "fusion-features-1",
                "ais_only",
                "synthetic",
                0,
                "synthetic",
                "SYN-01",
                "2026-01-01T04:00:00.000Z",
                30.0,
                "hash-001",
                0.72,
                "high",
                0.33,
                0.85,
                1,
                "{}",
                "2026-01-01T04:00:00.000Z",
            ),
        )
        database.execute(
            "INSERT INTO ingest_batches (batch_id, content_sha256, source_name, message_count, landed_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("batch-0000000000000001", "sha-001", "synthetic", 1, "2026-01-01T03:00:00.000Z"),
        )
        database.execute(
            "INSERT INTO raw_messages (raw_id, batch_id, seq, source, received_at, content_hash, payload, landed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "raw-0000000000000001",
                "batch-0000000000000001",
                1,
                "ais",
                "2026-01-01T03:00:00.000Z",
                "ch-001",
                "{}",
                "2026-01-01T03:00:00.000Z",
            ),
        )
        database.execute(
            "INSERT INTO normalized_messages "
            "(raw_id, batch_id, source, content_hash, late_arrival, format_normalized, fields_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "raw-0000000000000001",
                "batch-0000000000000001",
                "ais",
                "ch-001",
                0,
                0,
                "{}",
            ),
        )
        database.execute(
            "INSERT INTO events "
            "(event_id, batch_id, event_type, status, anchor_raw_id, mmsi, started_at, started_at_ms, "
            "ended_at, ended_at_ms, lat, lon, details_json, detected_at, is_current) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "evt-0000000000000001",
                "batch-0000000000000001",
                "ais_gap",
                "confirmed",
                "raw-0000000000000001",
                "999100001",
                "2026-01-01T03:00:00.000Z",
                1767236400000,
                "2026-01-01T03:10:00.000Z",
                1767237000000,
                24.1,
                120.2,
                "{}",
                "2026-01-01T03:10:00.000Z",
                1,
            ),
        )
        database.execute(
            "INSERT INTO ais_mode_audit_log "
            "(audit_id, action, actor, actor_role, previous_mode, new_mode, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "aim-0000000000000001",
                "mode_changed",
                "carol.wang",
                "operator",
                "synthetic",
                "live",
                ais_mode_reason,
                "2026-01-01T04:30:00.000Z",
            ),
        )
        database.execute(
            "INSERT INTO event_dispositions "
            "(disposition_id, event_id, seq, previous_status, new_status, operator_role, note, disposed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "dsp-0000000000000001",
                "evt-0000000000000001",
                1,
                "pending",
                "confirmed",
                "duty_operator",
                "港務值班室確認異常中斷",
                "2026-01-01T03:30:00.000Z",
            ),
        )
    return long_reason, ais_mode_reason


def test_audit_events_rbac_masking_and_filters(client: TestClient, database: Database) -> None:
    long_reason, ais_mode_reason = _seed_unified_audit_rows(database)
    assert len(long_reason) > OPERATOR_NOTE_MAX_CHARS
    assert len(ais_mode_reason) > OPERATOR_NOTE_MAX_CHARS

    # 省略 X-Actor-Role 時必須 fail-closed 預設為最嚴格遮罩 viewer
    omitted = client.get("/api/audit/events")
    assert omitted.status_code == 200, omitted.text
    omitted_body = omitted.json()
    assert omitted_body["effective_role"] == "viewer"
    assert omitted_body["masking_level"] == "strict"
    assert omitted_body["total"] == 5
    items_v = omitted_body["items"]
    assert [row["table_name"] for row in items_v] == [
        "workflow_audit_log",
        "track_lineage_events",
        "ais_mode_audit_log",
        "fusion_inference_records",
        "event_dispositions",
    ]
    assert items_v[0]["actor"] == "a***n"
    assert items_v[0]["note_or_reason"] == MASKED_NOTE_PLACEHOLDER
    assert items_v[2]["audit_key"] == "ais_mode_audit_log:aim-0000000000000001"
    assert items_v[2]["action"] == "mode_changed:synthetic->live"
    assert items_v[2]["reference_id"] == "synthetic->live"
    assert items_v[2]["actor"] == "c***g"
    assert items_v[2]["actor_role"] == "operator"
    assert items_v[2]["note_or_reason"] == MASKED_NOTE_PLACEHOLDER

    # viewer 明確指定
    viewer = client.get("/api/audit/events", headers={"X-Actor-Role": "viewer"}).json()
    assert viewer["masking_level"] == "strict"
    assert viewer["items"][1]["actor"] == "b***n"
    assert viewer["items"][1]["note_or_reason"] == MASKED_NOTE_PLACEHOLDER
    assert viewer["items"][2]["actor"] == "c***g"
    assert viewer["items"][2]["note_or_reason"] == MASKED_NOTE_PLACEHOLDER

    # operator 部分遮罩
    operator = client.get("/api/audit/events", headers={"X-Actor-Role": "operator"}).json()
    assert operator["effective_role"] == "operator"
    assert operator["masking_level"] == "partial"
    assert operator["items"][0]["actor"] == "a***n"
    assert operator["items"][1]["note_or_reason"] == "人工覆核航跡確認"
    assert operator["items"][0]["note_or_reason"].endswith(SUMMARIZED_NOTE_SUFFIX)
    assert operator["items"][2]["actor"] == "c***g"
    assert operator["items"][2]["note_or_reason"].endswith(SUMMARIZED_NOTE_SUFFIX)

    # approver 與 admin 不遮罩識別碼與備註
    approver = client.get("/api/audit/events", headers={"X-Actor-Role": "approver"}).json()
    assert approver["masking_level"] == "operational"
    assert approver["items"][0]["actor"] == "alice.chen"
    assert approver["items"][0]["note_or_reason"] == long_reason
    assert approver["items"][2]["actor"] == "carol.wang"
    assert approver["items"][2]["note_or_reason"] == ais_mode_reason

    admin = client.get("/api/audit/events", headers={"X-Actor-Role": "admin"}).json()
    assert admin["masking_level"] == "full"
    assert admin["items"][0]["actor"] == "alice.chen"
    assert admin["items"][0]["note_or_reason"] == long_reason
    assert admin["items"][2]["actor"] == "carol.wang"
    assert admin["items"][2]["note_or_reason"] == ais_mode_reason

    # 篩選單一資料表與分頁
    filtered = client.get(
        "/api/audit/events",
        headers={"X-Actor-Role": "admin"},
        params={"table_filter": "event_dispositions", "limit": 10, "offset": 0},
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["note_or_reason"] == "港務值班室確認異常中斷"

    ais_filtered = client.get(
        "/api/audit/events",
        headers={"X-Actor-Role": "admin"},
        params={"table_filter": "ais_mode_audit_log", "limit": 10, "offset": 0},
    )
    assert ais_filtered.status_code == 200
    assert ais_filtered.json()["total"] == 1
    assert ais_filtered.json()["items"][0]["table_name"] == "ais_mode_audit_log"
    assert ais_filtered.json()["items"][0]["actor"] == "carol.wang"
    assert ais_filtered.json()["items"][0]["note_or_reason"] == ais_mode_reason

    # 無效角色標頭回傳 403 permission_denied
    invalid = client.get("/api/audit/events", headers={"X-Actor-Role": "superroot"})
    assert invalid.status_code == 403
    assert invalid.json()["error"]["code"] == "permission_denied"


def test_replay_http_endpoints_and_validation(client: TestClient) -> None:
    resp_a = client.post("/api/replay/run", json={"seed": 42, "sample_count": 80})
    resp_b = client.post("/api/replay/run", json={"seed": 42, "sample_count": 80})
    assert resp_a.status_code == 200, resp_a.text
    assert resp_b.status_code == 200, resp_b.text
    assert resp_a.json()["report_hash"] == resp_b.json()["report_hash"]
    assert resp_a.json()["is_synthetic"] is True

    bad_replay = client.post("/api/replay/run", json={"seed": 42, "extra_field": 1})
    assert bad_replay.status_code == 422

    ab_resp = client.post(
        "/api/replay/ab-compare",
        json={"seed": 42, "sample_count": 80, "threshold_a": 0.35, "threshold_b": 0.65},
    )
    assert ab_resp.status_code == 200, ab_resp.text
    assert len(ab_resp.json()["variants"]) == 6

    bad_ab = client.post("/api/replay/ab-compare", json={"threshold_a": 0.99})
    assert bad_ab.status_code == 422


def test_websocket_events_heartbeat_ping_and_disconnect(client: TestClient) -> None:
    hub = get_realtime_hub()
    before_count = hub.active_count()

    with client.websocket_connect("/api/ws/events", headers={"host": "localhost"}) as ws:
        assert hub.active_count() == before_count + 1
        welcome: dict[str, Any] = ws.receive_json()
        assert welcome["event_type"] == "heartbeat"
        assert welcome["payload_summary"] == "connected"
        assert welcome["data_mode"] == "synthetic"
        assert welcome["staleness_level"] in {"live", "stale", "expired"}
        assert "position_at" in welcome
        assert "age_s" in welcome

        ws.send_text("ping")
        pong: dict[str, Any] = ws.receive_json()
        assert pong["event_type"] == "heartbeat"
        assert pong["payload_summary"] == "pong"
        assert pong["staleness_level"] == "live"

        ws.send_text("status")
        ack: dict[str, Any] = ws.receive_json()
        assert ack["event_type"] == "heartbeat"
        assert ack["payload_summary"] == "ack"

        delivered = asyncio.run(
            hub.broadcast(
                RealtimeEventMessage(
                    event_type="freshness_alert",
                    timestamp="2026-01-01T00:00:00.000Z",
                    data_mode="live",
                    source="digitraffic",
                    station="FI-01",
                    position_at="2025-12-31T20:00:00.000Z",
                    age_s=14400.0,
                    staleness_level="expired",
                    payload_summary="stale_feed_detected",
                )
            )
        )
        assert delivered == 1
        pushed: dict[str, Any] = ws.receive_json()
        assert pushed["event_type"] == "freshness_alert"
        assert pushed["staleness_level"] == "expired"

    assert hub.active_count() == before_count


def test_sqlite_backup_and_restore_scripts_round_trip(tmp_path: Path) -> None:
    source_db = tmp_path / "source.db"
    backup_file = tmp_path / "backups" / "snapshot.db"
    restored_db = tmp_path / "restored" / "restored.db"

    conn = sqlite3.connect(source_db)
    try:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT NOT NULL)")
        conn.executemany(
            "INSERT INTO items (id, label) VALUES (?, ?)",
            [(1, "alpha"), (2, "beta"), (3, "gamma")],
        )
        conn.commit()
    finally:
        conn.close()

    backup_proc = subprocess.run(
        [str(_BACKUP_SCRIPT), str(backup_file), f"sqlite:///{source_db}"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert backup_proc.returncode == 0, backup_proc.stderr
    assert backup_file.is_file()

    restore_proc = subprocess.run(
        [str(_RESTORE_SCRIPT), str(backup_file), f"sqlite:///{restored_db}"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert restore_proc.returncode == 0, restore_proc.stderr
    assert restored_db.is_file()

    restored_conn = sqlite3.connect(restored_db)
    try:
        rows = restored_conn.execute("SELECT id, label FROM items ORDER BY id").fetchall()
    finally:
        restored_conn.close()

    assert rows == [(1, "alpha"), (2, "beta"), (3, "gamma")]

    # 缺少參數與不支援協定必須 fail fast
    bad_backup = subprocess.run(
        [str(_BACKUP_SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert bad_backup.returncode != 0

    bad_scheme = subprocess.run(
        [str(_BACKUP_SCRIPT), str(backup_file), "mysql://invalid"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert bad_scheme.returncode != 0

    missing_restore = subprocess.run(
        [str(_RESTORE_SCRIPT), str(tmp_path / "nope.db"), f"sqlite:///{restored_db}"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert missing_restore.returncode != 0
