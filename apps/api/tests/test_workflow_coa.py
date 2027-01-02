"""M7 輕量 RBAC、決策工作流狀態機、民用行動方案（COA）與不可變稽核測試。"""

from __future__ import annotations

import sqlite3
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.db_roles import RUNTIME_PRIVILEGES, _PROTECTED_TABLES
from api.errors import ApiError
from api.main import create_app
from api.workflow import repository, service
from api.workflow.coa import CoaWeights, recommend_action_plans
from api.workflow.rbac import (
    ALL_PERMISSIONS,
    ALL_ROLES,
    has_permission,
    parse_actor_role,
    required_approval_permission,
)
from api.workflow.state_machine import is_sla_overdue


def _count_tasks(database: Database) -> int:
    return int(database.fetch_all("SELECT COUNT(*) AS cnt FROM tasks")[0]["cnt"])


def _audit_actions(client: TestClient, case_id: str | None = None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"limit": 500}
    if case_id is not None:
        params["case_id"] = case_id
    resp = client.get(
        "/api/workflow/audit",
        headers={"X-Actor-Role": "admin"},
        params=params,
    )
    assert resp.status_code == 200
    return list(resp.json()["items"])


def _create_case(
    client: TestClient,
    *,
    role: str = "operator",
    severity: str = "high",
    title: str = "異常停泊事件確認",
    sla_due_at: str | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": title,
        "severity": severity,
        "source": "ais_fusion",
        "actor": f"{role}:duty",
        "lat": 24.123,
        "lon": 120.456,
        "station": "ST-01",
        "position_at": "2026-01-01T05:00:00.000Z",
        "age_s": 12.5,
    }
    if sla_due_at is not None:
        payload["sla_due_at"] = sla_due_at
    if event_id is not None:
        payload["event_id"] = event_id
    resp = client.post("/api/workflow/cases", headers={"X-Actor-Role": role}, json=payload)
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


def test_workflow_db_roles_registration() -> None:
    assert set(RUNTIME_PRIVILEGES["workflow_audit_log"]) == {"SELECT", "INSERT"}
    assert "workflow_audit_log" in _PROTECTED_TABLES
    assert set(RUNTIME_PRIVILEGES["workflow_cases"]) == {"SELECT", "INSERT", "UPDATE"}
    assert set(RUNTIME_PRIVILEGES["action_plans"]) == {"SELECT", "INSERT", "UPDATE"}


def test_workflow_audit_log_is_append_only(database: Database, client: TestClient) -> None:
    case = _create_case(client, severity="medium", title="稽核不可變測試")
    case_id = case["case_id"]
    before = database.fetch_all(
        "SELECT audit_id, action, reason FROM workflow_audit_log WHERE case_id = ?",
        (case_id,),
    )
    assert len(before) == 1

    mutation_error = (
        sqlite3.IntegrityError
        if database.dialect == "sqlite"
        else psycopg.errors.RaiseException
    )
    with pytest.raises(mutation_error, match="workflow_audit_log 僅允許新增"):
        with database.transaction():
            database.execute(
                "UPDATE workflow_audit_log SET reason = 'tampered' WHERE case_id = ?",
                (case_id,),
            )

    with pytest.raises(mutation_error, match="workflow_audit_log 僅允許新增"):
        with database.transaction():
            database.execute(
                "DELETE FROM workflow_audit_log WHERE case_id = ?",
                (case_id,),
            )

    if database.dialect == "postgresql":
        with pytest.raises(mutation_error, match="workflow_audit_log 僅允許新增"):
            with database.transaction():
                database.execute("TRUNCATE workflow_audit_log")

    after = database.fetch_all(
        "SELECT audit_id, action, reason FROM workflow_audit_log WHERE case_id = ?",
        (case_id,),
    )
    assert after == before


def test_rbac_matrix_and_invalid_role_headers(client: TestClient, database: Database) -> None:
    resp = client.get("/api/workflow/rbac/matrix")
    assert resp.status_code == 200
    body = resp.json()
    role_map = {item["role"]: set(item["permissions"]) for item in body["roles"]}
    assert set(role_map) == set(ALL_ROLES)
    assert role_map["viewer"] == {"workflow:read", "audit:read"}
    assert "coa:approve_low" in role_map["operator"]
    assert "coa:approve_medium" not in role_map["operator"]
    assert "coa:approve_high" not in role_map["operator"]
    assert "task:execute" in role_map["operator"]
    assert "coa:approve_high" in role_map["approver"]
    assert "workflow:escalate" in role_map["approver"]
    assert "task:execute" not in role_map["approver"]
    assert role_map["admin"] == set(ALL_PERMISSIONS)

    assert parse_actor_role(" Operator ") == "operator"
    assert has_permission("approver", required_approval_permission("high")) is True
    assert has_permission("operator", required_approval_permission("high")) is False

    # 無效或缺失的 X-Actor-Role 標頭回傳 403 並於寫入嘗試留下稽核紀錄
    bad_matrix = client.get("/api/workflow/rbac/matrix", headers={"X-Actor-Role": "superboss"})
    assert bad_matrix.status_code == 403
    assert bad_matrix.json()["error"]["code"] == "permission_denied"

    missing_hdr = client.post(
        "/api/workflow/cases",
        json={
            "title": "無角色測試",
            "severity": "low",
            "source": "ais",
            "actor": "anon",
        },
    )
    assert missing_hdr.status_code == 403
    assert missing_hdr.json()["error"]["code"] == "permission_denied"

    invalid_hdr = client.post(
        "/api/workflow/cases",
        headers={"X-Actor-Role": "captain_unknown"},
        json={
            "title": "非法角色測試",
            "severity": "low",
            "source": "ais",
            "actor": "anon",
        },
    )
    assert invalid_hdr.status_code == 403
    assert invalid_hdr.json()["error"]["code"] == "permission_denied"

    denied = _audit_actions(client)
    denied_rows = [row for row in denied if row["action"] == "permission_denied"]
    assert len(denied_rows) == 2
    assert {row["actor_role"] for row in denied_rows} == {"missing", "captain_unknown"}
    assert _count_tasks(database) == 0


def test_viewer_is_strictly_read_only(client: TestClient, database: Database) -> None:
    case = _create_case(client, severity="low", title="唯讀檢視測試")
    case_id = case["case_id"]

    assert client.get("/api/workflow/cases", headers={"X-Actor-Role": "viewer"}).status_code == 200
    assert (
        client.get(f"/api/workflow/cases/{case_id}", headers={"X-Actor-Role": "viewer"}).status_code
        == 200
    )
    assert client.get("/api/workflow/audit", headers={"X-Actor-Role": "viewer"}).status_code == 200

    create_resp = client.post(
        "/api/workflow/cases",
        headers={"X-Actor-Role": "viewer"},
        json={"title": "越權建立", "severity": "low", "source": "ais", "actor": "v1"},
    )
    assert create_resp.status_code == 403
    trans_resp = client.post(
        f"/api/workflow/cases/{case_id}/transition",
        headers={"X-Actor-Role": "viewer"},
        json={"target_status": "triaged", "actor": "v1", "reason": "越權分流"},
    )
    assert trans_resp.status_code == 403
    rec_resp = client.post(
        f"/api/workflow/cases/{case_id}/plans/recommend",
        headers={"X-Actor-Role": "viewer"},
        json={"actor": "v1"},
    )
    assert rec_resp.status_code == 403
    assert _count_tasks(database) == 0

    denied = [row for row in _audit_actions(client) if row["action"] == "permission_denied"]
    assert len(denied) == 3


def test_end_to_end_civilian_workflow_and_hard_approval_rule(
    client: TestClient, database: Database
) -> None:
    # 1. operator 建立高嚴重度案件
    case = _create_case(client, severity="high", title="航道低速漂航需人工核實")
    case_id = case["case_id"]
    assert case["status"] == "new"
    assert case["severity"] == "high"
    assert _count_tasks(database) == 0

    # 2. new -> triaged -> assigned
    t1 = client.post(
        f"/api/workflow/cases/{case_id}/transition",
        headers={"X-Actor-Role": "operator"},
        json={
            "target_status": "triaged",
            "expected_status": "new",
            "actor": "op-1",
            "reason": "初判偏離正常航道",
        },
    )
    assert t1.status_code == 200
    assert t1.json()["status"] == "triaged"

    t2 = client.post(
        f"/api/workflow/cases/{case_id}/transition",
        headers={"X-Actor-Role": "operator"},
        json={
            "target_status": "assigned",
            "expected_status": "triaged",
            "actor": "op-1",
            "assignee": "duty-team-a",
            "reason": "指派值班小組評估方案",
        },
    )
    assert t2.status_code == 200
    assert t2.json()["assignee"] == "duty-team-a"

    # 3. 推薦 5 個民用行動方案（絕不建立任務！）
    rec = client.post(
        f"/api/workflow/cases/{case_id}/plans/recommend",
        headers={"X-Actor-Role": "operator"},
        json={"actor": "op-1"},
    )
    assert rec.status_code == 200
    plans = rec.json()["plans"]
    assert len(plans) == 5
    assert {p["action_type"] for p in plans} == {
        "increase_sampling",
        "dispatch_uav",
        "notify_patrol_vessel",
        "contact_port",
        "continue_monitoring",
    }
    assert all(p["is_synthetic"] is True for p in plans)
    assert all(p["status"] == "proposed" for p in plans)
    assert all(p["task_id"] is None for p in plans)
    assert _count_tasks(database) == 0

    high_plan = next(p for p in plans if p["action_type"] == "dispatch_uav")
    assert high_plan["approval_level"] == "high"
    reject_target = next(p for p in plans if p["action_type"] == "continue_monitoring")

    # 4. 硬核准規則：operator 嘗試核准 high 等級方案 -> 403 + 稽核 + ZERO tasks!
    denied_approve = client.post(
        f"/api/workflow/plans/{high_plan['plan_id']}/approve",
        headers={"X-Actor-Role": "operator"},
        json={"actor": "op-1", "reason": "嘗試自行核准"},
    )
    assert denied_approve.status_code == 403
    assert denied_approve.json()["error"]["code"] == "permission_denied"
    assert _count_tasks(database) == 0

    denied_audits = [
        row for row in _audit_actions(client, case_id) if row["action"] == "permission_denied"
    ]
    assert len(denied_audits) == 1
    assert denied_audits[0]["plan_id"] == high_plan["plan_id"]
    assert denied_audits[0]["details"]["required_permission"] == "coa:approve_high"

    # 5. approver 核准 high 方案 -> 恰好建立 1 筆 tasks 資料列
    approved = client.post(
        f"/api/workflow/plans/{high_plan['plan_id']}/approve",
        headers={"X-Actor-Role": "approver"},
        json={"actor": "apr-1", "reason": "同意派遣民用無人機進行影像核實"},
    )
    assert approved.status_code == 200
    approved_body = approved.json()
    assert approved_body["plan"]["status"] == "approved"
    assert approved_body["plan"]["decided_role"] == "approver"
    task_id = approved_body["task"]["task_id"]
    assert approved_body["plan"]["task_id"] == task_id
    assert approved_body["task"]["status"] == "approved"
    assert approved_body["task"]["assignee"] == "duty-team-a"
    assert _count_tasks(database) == 1

    # 6. 駁回另一方案 -> 絕不建立額外任務
    rejected = client.post(
        f"/api/workflow/plans/{reject_target['plan_id']}/reject",
        headers={"X-Actor-Role": "operator"},
        json={"actor": "op-1", "reason": "高風險案件不適合僅維持常態監控"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["task_id"] is None
    assert _count_tasks(database) == 1

    # 7. 職責分離：approver 不可直接執行任務；operator 執行並回填稽核時間軸
    exec_denied = client.post(
        f"/api/workflow/tasks/{task_id}/execution",
        headers={"X-Actor-Role": "approver"},
        json={
            "status": "in_progress",
            "actor": "apr-1",
            "result_summary": "嘗試直接回填執行",
        },
    )
    assert exec_denied.status_code == 403

    exec_start = client.post(
        f"/api/workflow/tasks/{task_id}/execution",
        headers={"X-Actor-Role": "operator"},
        json={
            "status": "in_progress",
            "actor": "op-1",
            "result_summary": "民用觀測無人機已依核准航線起飛",
        },
    )
    assert exec_start.status_code == 200
    assert exec_start.json()["status"] == "in_progress"

    exec_done = client.post(
        f"/api/workflow/tasks/{task_id}/execution",
        headers={"X-Actor-Role": "operator"},
        json={
            "status": "completed",
            "actor": "op-1",
            "result_summary": "已完成影像核實，確認為漁船機械故障漂航",
        },
    )
    assert exec_done.status_code == 200
    assert exec_done.json()["status"] == "completed"

    # 8. assigned -> monitoring -> resolved
    assert (
        client.post(
            f"/api/workflow/cases/{case_id}/transition",
            headers={"X-Actor-Role": "operator"},
            json={"target_status": "monitoring", "actor": "op-1", "reason": "持續關注拖帶進度"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/workflow/cases/{case_id}/transition",
            headers={"X-Actor-Role": "operator"},
            json={"target_status": "resolved", "actor": "op-1", "reason": "已由港務確認安全結案"},
        ).status_code
        == 200
    )

    # 9. 檢核完整明細與不可變稽核時間軸
    detail = client.get(f"/api/workflow/cases/{case_id}", headers={"X-Actor-Role": "viewer"})
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["case"]["status"] == "resolved"
    assert detail_body["case"]["sla_overdue"] is False
    assert len(detail_body["plans"]) == 5
    assert len(detail_body["tasks"]) == 1
    actions = [item["action"] for item in detail_body["audit"]]
    assert "case_created" in actions
    assert actions.count("status_transition") == 4
    assert actions.count("plan_proposed") == 5
    assert actions.count("permission_denied") == 1
    assert actions.count("plan_approved") == 1
    assert actions.count("plan_rejected") == 1
    assert actions.count("task_execution_updated") == 2


def test_dismissal_reason_required_and_terminal(client: TestClient) -> None:
    case = _create_case(client, severity="low", title="誤報駁回測試")
    case_id = case["case_id"]

    missing_reason = client.post(
        f"/api/workflow/cases/{case_id}/transition",
        headers={"X-Actor-Role": "operator"},
        json={"target_status": "dismissed", "actor": "op-1", "reason": "疑似誤報"},
    )
    assert missing_reason.status_code == 422

    unexpected_reason = client.post(
        f"/api/workflow/cases/{case_id}/transition",
        headers={"X-Actor-Role": "operator"},
        json={
            "target_status": "triaged",
            "actor": "op-1",
            "reason": "不應帶原因碼",
            "dismissal_reason_code": "false_alarm",
        },
    )
    assert unexpected_reason.status_code == 422

    dismissed = client.post(
        f"/api/workflow/cases/{case_id}/transition",
        headers={"X-Actor-Role": "operator"},
        json={
            "target_status": "dismissed",
            "actor": "op-1",
            "reason": "確認為感測雜訊",
            "dismissal_reason_code": "sensor_artifact",
        },
    )
    assert dismissed.status_code == 200
    assert dismissed.json()["dismissal_reason_code"] == "sensor_artifact"

    reopen = client.post(
        f"/api/workflow/cases/{case_id}/transition",
        headers={"X-Actor-Role": "admin"},
        json={"target_status": "triaged", "actor": "adm-1", "reason": "嘗試重啟已結案案件"},
    )
    assert reopen.status_code == 409
    assert reopen.json()["error"]["code"] == "invalid_workflow_transition"


def test_sla_overdue_and_escalation(client: TestClient) -> None:
    overdue_high = _create_case(
        client,
        severity="high",
        title="高嚴重度逾期案件",
        sla_due_at="2026-01-01T00:15:00.000Z",
    )
    fresh_high = _create_case(
        client,
        severity="high",
        title="高嚴重度未逾期案件",
        sla_due_at="2026-01-01T05:00:00.000Z",
    )
    overdue_low = _create_case(
        client,
        severity="low",
        title="低嚴重度逾期案件",
        sla_due_at="2026-01-01T00:15:00.000Z",
    )

    assert is_sla_overdue(100, "new", 101) is True
    assert is_sla_overdue(100, "resolved", 999) is False
    assert is_sla_overdue(100, "dismissed", 999) is False

    denied = client.post(
        "/api/workflow/cases/escalate-sla",
        headers={"X-Actor-Role": "operator"},
        json={"actor": "op-1", "now": "2026-01-01T01:00:00.000Z"},
    )
    assert denied.status_code == 403

    escalated = client.post(
        "/api/workflow/cases/escalate-sla",
        headers={"X-Actor-Role": "approver"},
        json={"actor": "apr-1", "now": "2026-01-01T01:00:00.000Z"},
    )
    assert escalated.status_code == 200
    assert escalated.json()["escalated_count"] == 1
    assert escalated.json()["cases"][0]["case_id"] == overdue_high["case_id"]
    assert escalated.json()["cases"][0]["escalated"] is True

    # 冪等重跑不重複升級
    again = client.post(
        "/api/workflow/cases/escalate-sla",
        headers={"X-Actor-Role": "approver"},
        json={"actor": "apr-1", "now": "2026-01-01T01:05:00.000Z"},
    )
    assert again.status_code == 200
    assert again.json()["escalated_count"] == 0

    filtered = client.get(
        "/api/workflow/cases",
        headers={"X-Actor-Role": "viewer"},
        params={"escalated_only": True},
    )
    assert filtered.status_code == 200
    assert [c["case_id"] for c in filtered.json()["items"]] == [overdue_high["case_id"]]
    assert fresh_high["case_id"] != overdue_high["case_id"]
    assert overdue_low["case_id"] != overdue_high["case_id"]

    esc_audits = [
        row for row in _audit_actions(client, overdue_high["case_id"])
        if row["action"] == "sla_escalated"
    ]
    assert len(esc_audits) == 1


def test_conflicts_and_cas_duplicate_decisions(client: TestClient, database: Database) -> None:
    case = _create_case(client, severity="medium", title="併發與重複決策測試")
    case_id = case["case_id"]

    # 過期 expected_status -> 409 workflow_conflict
    stale = client.post(
        f"/api/workflow/cases/{case_id}/transition",
        headers={"X-Actor-Role": "operator"},
        json={
            "target_status": "triaged",
            "expected_status": "assigned",
            "actor": "op-1",
            "reason": "使用過期狀態嘗試轉移",
        },
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "workflow_conflict"

    # 不存在的事件外鍵 -> 404 event_not_found
    bad_ev = client.post(
        "/api/workflow/cases",
        headers={"X-Actor-Role": "operator"},
        json={
            "title": "無效事件關聯",
            "severity": "low",
            "source": "ais",
            "actor": "op-1",
            "event_id": "evt-0000000000000000",
        },
    )
    assert bad_ev.status_code == 404
    assert bad_ev.json()["error"]["code"] == "event_not_found"

    plans = client.post(
        f"/api/workflow/cases/{case_id}/plans/recommend",
        headers={"X-Actor-Role": "operator"},
        json={"actor": "op-1"},
    ).json()["plans"]
    target_plan = next(p for p in plans if p["approval_level"] == "low")

    first = client.post(
        f"/api/workflow/plans/{target_plan['plan_id']}/approve",
        headers={"X-Actor-Role": "operator"},
        json={"actor": "op-1", "reason": "核准低風險方案"},
    )
    assert first.status_code == 200
    assert _count_tasks(database) == 1

    # 重複核准與核准後再駁回皆為 409 workflow_conflict，不額外建立任務
    dup_approve = client.post(
        f"/api/workflow/plans/{target_plan['plan_id']}/approve",
        headers={"X-Actor-Role": "admin"},
        json={"actor": "adm-1", "reason": "重複核准"},
    )
    assert dup_approve.status_code == 409
    assert dup_approve.json()["error"]["code"] == "workflow_conflict"

    dup_reject = client.post(
        f"/api/workflow/plans/{target_plan['plan_id']}/reject",
        headers={"X-Actor-Role": "admin"},
        json={"actor": "adm-1", "reason": "核准後嘗試駁回"},
    )
    assert dup_reject.status_code == 409
    assert dup_reject.json()["error"]["code"] == "workflow_conflict"
    assert _count_tasks(database) == 1

    # 任務狀態非法轉移 -> 409 invalid_workflow_transition
    task_id = first.json()["task"]["task_id"]
    client.post(
        f"/api/workflow/tasks/{task_id}/execution",
        headers={"X-Actor-Role": "operator"},
        json={"status": "completed", "actor": "op-1", "result_summary": "已完成"},
    )
    bad_task_trans = client.post(
        f"/api/workflow/tasks/{task_id}/execution",
        headers={"X-Actor-Role": "operator"},
        json={"status": "in_progress", "actor": "op-1", "result_summary": "嘗試退回執行中"},
    )
    assert bad_task_trans.status_code == 409
    assert bad_task_trans.json()["error"]["code"] == "invalid_workflow_transition"


def test_adjustable_coa_weights_change_ranking() -> None:
    coverage_heavy = recommend_action_plans(
        "high",
        weights=CoaWeights(coverage_weight=0.90, speed_weight=0.05, cost_weight=0.025, risk_weight=0.025),
    )
    cost_heavy = recommend_action_plans(
        "high",
        weights=CoaWeights(coverage_weight=0.05, speed_weight=0.05, cost_weight=0.85, risk_weight=0.05),
    )
    assert len(coverage_heavy) == 5
    assert len(cost_heavy) == 5
    assert coverage_heavy[0].action_type == "dispatch_uav"
    assert cost_heavy[0].action_type == "continue_monitoring"
    assert coverage_heavy[0].total_score >= coverage_heavy[-1].total_score
    assert cost_heavy[0].total_score >= cost_heavy[-1].total_score
    for plan in coverage_heavy:
        assert abs(sum(f.contribution for f in plan.factors) - plan.total_score) < 1e-5


def _assert_no_forbidden_openapi_keywords(node: object, path: str = "$") -> None:
    if isinstance(node, dict):
        if node.get("additionalProperties") is True:
            raise AssertionError(f"發現禁止的 additionalProperties: true 於 {path}")
        if "exclusiveMinimum" in node or "exclusiveMaximum" in node:
            raise AssertionError(f"發現禁止的 exclusiveMinimum/exclusiveMaximum 於 {path}")
        for key, value in node.items():
            _assert_no_forbidden_openapi_keywords(value, f"{path}.{key}")
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _assert_no_forbidden_openapi_keywords(item, f"{path}[{idx}]")


def test_workflow_openapi_is_strict() -> None:
    schema = create_app().openapi()
    _assert_no_forbidden_openapi_keywords(schema)
    workflow_paths = {p: item for p, item in schema["paths"].items() if p.startswith("/api/workflow/")}
    assert len(workflow_paths) == 10
    operation_count = 0
    for path, path_item in workflow_paths.items():
        for method, operation in path_item.items():
            operation_count += 1
            for param in operation.get("parameters", []):
                assert param["in"] in {"query", "path"}, f"{method.upper()} {path} 含不支援參數位置 {param['in']}"
    assert operation_count == 11


def test_transition_rejects_new_and_create_validates_optional_fields(
    client: TestClient, database: Database
) -> None:
    case = _create_case(client, severity="low", title="邊界輸入驗證")
    case_id = case["case_id"]

    # API 層拒絕 target_status="new" -> 422
    bad_target = client.post(
        f"/api/workflow/cases/{case_id}/transition",
        headers={"X-Actor-Role": "operator"},
        json={"target_status": "new", "actor": "op-1", "reason": "非法目標狀態"},
    )
    assert bad_target.status_code == 422

    # 直接呼叫服務層亦轉換為 ApiError(409, "invalid_workflow_transition")
    with pytest.raises(ApiError) as exc_info:
        service.transition_case(
            database,
            raw_role="operator",
            case_id=case_id,
            target_status="new",
            actor="op-1",
            reason="直接呼叫非法目標狀態",
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "invalid_workflow_transition"

    # 可選文字欄位拒絕 NUL 字元
    nul_track = client.post(
        "/api/workflow/cases",
        headers={"X-Actor-Role": "operator"},
        json={
            "title": "含空字元識別碼",
            "severity": "low",
            "source": "ais",
            "actor": "op-1",
            "track_id": "trk\u0000bad",
        },
    )
    assert nul_track.status_code == 422

    # 可選浮點欄位拒絕 Infinity / 溢位浮點數
    inf_age = client.post(
        "/api/workflow/cases",
        headers={"X-Actor-Role": "operator", "Content-Type": "application/json"},
        content='{"title":"無限大測試","severity":"low","source":"ais","actor":"op-1","age_s":1e309}',
    )
    assert inf_age.status_code == 422


def test_viewer_denied_even_for_nonexistent_plan_id(
    client: TestClient, database: Database
) -> None:
    missing_plan_id = "pln-0000000000000000"

    approve_resp = client.post(
        f"/api/workflow/plans/{missing_plan_id}/approve",
        headers={"X-Actor-Role": "viewer"},
        json={"actor": "v-1", "reason": "嘗試核准不存在計畫"},
    )
    assert approve_resp.status_code == 403
    assert approve_resp.json()["error"]["code"] == "permission_denied"

    reject_resp = client.post(
        f"/api/workflow/plans/{missing_plan_id}/reject",
        headers={"X-Actor-Role": "viewer"},
        json={"actor": "v-1", "reason": "嘗試駁回不存在計畫"},
    )
    assert reject_resp.status_code == 403
    assert reject_resp.json()["error"]["code"] == "permission_denied"

    denied_rows = [row for row in _audit_actions(client) if row["action"] == "permission_denied"]
    assert len(denied_rows) == 2
    assert {row["plan_id"] for row in denied_rows} == {missing_plan_id}
    assert _count_tasks(database) == 0


def test_approve_plan_cas_failure_rolls_back_task_insert(
    client: TestClient, database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _create_case(client, severity="high", title="CAS 回滾測試")
    plans = client.post(
        f"/api/workflow/cases/{case['case_id']}/plans/recommend",
        headers={"X-Actor-Role": "operator"},
        json={"actor": "op-1"},
    ).json()["plans"]
    target_plan = next(p for p in plans if p["approval_level"] == "high")

    monkeypatch.setattr(repository, "decide_plan_cas", lambda *_args, **_kwargs: 0)
    with pytest.raises(ApiError) as exc_info:
        service.approve_plan(
            database,
            raw_role="approver",
            plan_id=target_plan["plan_id"],
            actor="apr-1",
            reason="模擬併發 CAS 失敗",
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "workflow_conflict"
    assert _count_tasks(database) == 0
