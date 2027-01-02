"""M7 民用決策工作流服務層：RBAC 強制執行、CAS 併發防護、硬核准規則與不可變稽核。"""

from __future__ import annotations

import json
import uuid
from typing import Any, cast

from api.db import Database
from api.errors import ApiError
from api.pipeline.timeutil import now_text, parse_iso_ms
from api.workflow import repository
from api.workflow.coa import CoaWeights, recommend_action_plans
from api.workflow.rbac import (
    ApprovalLevel,
    Permission,
    RbacRole,
    has_permission,
    parse_actor_role,
    required_approval_permission,
    required_transition_permission,
    sanitize_role_label,
)
from api.workflow.state_machine import (
    DismissalReasonCode,
    InvalidWorkflowTransitionError,
    Severity,
    TaskExecutionStatus,
    WorkflowStatus,
    compute_sla_due,
    is_sla_overdue,
    validate_task_execution_transition,
    validate_transition,
)


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def _current_ms() -> tuple[str, int]:
    ts = now_text()
    ms = parse_iso_ms(ts)
    if ms is None:
        raise RuntimeError("無法解析系統目前時間")
    return ts, ms


def _record_permission_denied(
    database: Database,
    *,
    actor: str,
    actor_role: str,
    reason: str,
    case_id: str | None = None,
    plan_id: str | None = None,
    task_id: str | None = None,
    details: dict[str, object] | None = None,
) -> None:
    """獨立交易立即提交 permission_denied 稽核紀錄，確保拋出 403 後仍不可撤銷。"""
    ts, _ = _current_ms()
    with database.transaction():
        repository.insert_audit_log(
            database,
            audit_id=_new_id("aud"),
            case_id=case_id,
            plan_id=plan_id,
            task_id=task_id,
            action="permission_denied",
            actor=actor,
            actor_role=actor_role,
            previous_status=None,
            new_status=None,
            reason=reason,
            details=details or {},
            created_at=ts,
        )


def resolve_role_or_forbid(
    database: Database,
    raw_role: str | None,
    *,
    actor: str,
    operation: str,
    case_id: str | None = None,
    plan_id: str | None = None,
    task_id: str | None = None,
    audit_on_deny: bool = True,
) -> RbacRole:
    """驗證 X-Actor-Role；缺漏或非法時寫入不可變稽核並拋出 403 permission_denied。"""
    try:
        return parse_actor_role(raw_role)
    except ValueError as exc:
        if audit_on_deny:
            _record_permission_denied(
                database,
                actor=actor,
                actor_role=sanitize_role_label(raw_role),
                reason=str(exc),
                case_id=case_id,
                plan_id=plan_id,
                task_id=task_id,
                details={
                    "operation": operation,
                    "raw_role": sanitize_role_label(raw_role),
                },
            )
        raise ApiError(403, "permission_denied", str(exc)) from None


def require_permission_or_forbid(
    database: Database,
    role: RbacRole,
    permission: Permission,
    *,
    actor: str,
    operation: str,
    case_id: str | None = None,
    plan_id: str | None = None,
    task_id: str | None = None,
    extra_details: dict[str, object] | None = None,
) -> None:
    if has_permission(role, permission):
        return
    message = f"角色 {role} 缺少執行 {operation} 所需權限 {permission}"
    details: dict[str, object] = {
        "operation": operation,
        "required_permission": permission,
    }
    if extra_details:
        details.update(extra_details)
    _record_permission_denied(
        database,
        actor=actor,
        actor_role=role,
        reason=message,
        case_id=case_id,
        plan_id=plan_id,
        task_id=task_id,
        details=details,
    )
    raise ApiError(403, "permission_denied", message)


def create_case(
    database: Database,
    *,
    raw_role: str | None,
    actor: str,
    title: str,
    severity: Severity,
    source: str,
    event_id: str | None = None,
    track_id: str | None = None,
    assignee: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    station: str | None = None,
    position_at: str | None = None,
    age_s: float | None = None,
    sla_due_at_override: str | None = None,
) -> dict[str, Any]:
    role = resolve_role_or_forbid(database, raw_role, actor=actor, operation="create_case")
    require_permission_or_forbid(
        database, role, "workflow:triage", actor=actor, operation="create_case"
    )
    if event_id is not None and not repository.event_exists(database, event_id):
        raise ApiError(404, "event_not_found", f"找不到事件 {event_id}")

    created_at, created_at_ms = _current_ms()
    if sla_due_at_override is not None:
        override_ms = parse_iso_ms(sla_due_at_override)
        if override_ms is None:
            raise ApiError(422, "invalid_request", "sla_due_at 格式須為含時區之 ISO 8601 時間")
        sla_due_at, sla_due_at_ms = sla_due_at_override, override_ms
    else:
        sla_due_at, sla_due_at_ms = compute_sla_due(created_at_ms, severity)

    case_id = _new_id("cas")
    row: dict[str, object] = {
        "case_id": case_id,
        "event_id": event_id,
        "track_id": track_id,
        "title": title,
        "severity": severity,
        "status": "new",
        "assignee": assignee,
        "dismissal_reason_code": None,
        "lat": lat,
        "lon": lon,
        "source": source,
        "station": station,
        "position_at": position_at,
        "age_s": age_s,
        "sla_due_at": sla_due_at,
        "sla_due_at_ms": sla_due_at_ms,
        "escalated": 0,
        "escalated_at": None,
        "created_by": actor,
        "created_at": created_at,
        "updated_at": created_at,
    }
    with database.transaction():
        repository.insert_case(database, row)
        repository.insert_audit_log(
            database,
            audit_id=_new_id("aud"),
            case_id=case_id,
            plan_id=None,
            task_id=None,
            action="case_created",
            actor=actor,
            actor_role=role,
            previous_status=None,
            new_status="new",
            reason=f"建立工作流案件：{title}",
            details={"severity": severity, "sla_due_at": sla_due_at},
            created_at=created_at,
        )
    created = repository.fetch_case(database, case_id)
    if created is None:
        raise RuntimeError("工作流案件寫入後讀取失敗")
    return created


def get_case_detail(
    database: Database,
    *,
    raw_role: str | None,
    case_id: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], bool]:
    role = resolve_role_or_forbid(
        database, raw_role, actor="reader", operation="get_case", case_id=case_id
    )
    require_permission_or_forbid(
        database, role, "workflow:read", actor="reader", operation="get_case", case_id=case_id
    )
    with database.snapshot():
        case_row = repository.fetch_case(database, case_id)
        if case_row is None:
            raise ApiError(404, "workflow_not_found", f"找不到工作流案件 {case_id}")
        plans = repository.list_plans_for_case(database, case_id)
        tasks = repository.fetch_tasks_for_case(database, case_id)
        audit_rows, _ = repository.list_audit_logs(database, case_id=case_id, limit=500, offset=0)
    _, now_ms = _current_ms()
    overdue = is_sla_overdue(
        int(case_row["sla_due_at_ms"]),
        cast(WorkflowStatus, str(case_row["status"])),
        now_ms,
    )
    return case_row, plans, tasks, audit_rows, overdue


def list_cases_checked(
    database: Database,
    *,
    raw_role: str | None,
    status: WorkflowStatus | None,
    severity: Severity | None,
    escalated_only: bool,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int, int]:
    role = resolve_role_or_forbid(database, raw_role, actor="reader", operation="list_cases")
    require_permission_or_forbid(
        database, role, "workflow:read", actor="reader", operation="list_cases"
    )
    with database.snapshot():
        rows, total = repository.list_cases(
            database,
            status=status,
            severity=severity,
            escalated_only=escalated_only,
            limit=limit,
            offset=offset,
        )
    _, now_ms = _current_ms()
    return rows, total, now_ms


def transition_case(
    database: Database,
    *,
    raw_role: str | None,
    case_id: str,
    target_status: WorkflowStatus,
    actor: str,
    reason: str,
    expected_status: WorkflowStatus | None = None,
    assignee: str | None = None,
    dismissal_reason_code: DismissalReasonCode | None = None,
) -> dict[str, Any]:
    role = resolve_role_or_forbid(
        database, raw_role, actor=actor, operation="transition_case", case_id=case_id
    )
    try:
        required_perm = required_transition_permission(target_status)
    except ValueError as exc:
        raise ApiError(409, "invalid_workflow_transition", str(exc)) from None
    require_permission_or_forbid(
        database,
        role,
        required_perm,
        actor=actor,
        operation="transition_case",
        case_id=case_id,
    )

    with database.transaction():
        case_row = repository.fetch_case(database, case_id)
        if case_row is None:
            raise ApiError(404, "workflow_not_found", f"找不到工作流案件 {case_id}")
        current_status = cast(WorkflowStatus, str(case_row["status"]))
        if expected_status is not None and current_status != expected_status:
            raise ApiError(
                409,
                "workflow_conflict",
                f"案件狀態已變更（預期 {expected_status}，實際 {current_status}）",
            )
        try:
            validate_transition(
                current_status,
                target_status,
                dismissal_reason_code=dismissal_reason_code,
            )
        except InvalidWorkflowTransitionError as exc:
            raise ApiError(409, "invalid_workflow_transition", str(exc)) from None
        except ValueError as exc:
            raise ApiError(422, "invalid_request", str(exc)) from None

        next_assignee = assignee if assignee is not None else (
            str(case_row["assignee"]) if case_row["assignee"] is not None else None
        )
        updated_at, _ = _current_ms()
        updated_rows = repository.transition_case_cas(
            database,
            case_id=case_id,
            expected_status=current_status,
            new_status=target_status,
            assignee=next_assignee,
            dismissal_reason_code=dismissal_reason_code,
            updated_at=updated_at,
        )
        if updated_rows != 1:
            raise ApiError(409, "workflow_conflict", "案件狀態已被其他作業更新，請重新整理後再試")

        repository.insert_audit_log(
            database,
            audit_id=_new_id("aud"),
            case_id=case_id,
            plan_id=None,
            task_id=None,
            action="status_transition",
            actor=actor,
            actor_role=role,
            previous_status=current_status,
            new_status=target_status,
            reason=reason,
            details={
                "assignee": next_assignee,
                "dismissal_reason_code": dismissal_reason_code,
            },
            created_at=updated_at,
        )

    refreshed = repository.fetch_case(database, case_id)
    if refreshed is None:
        raise RuntimeError("工作流案件轉移後讀取失敗")
    return refreshed


def escalate_overdue_cases(
    database: Database,
    *,
    raw_role: str | None,
    actor: str,
    reason: str,
    now_override: str | None = None,
) -> list[dict[str, Any]]:
    role = resolve_role_or_forbid(
        database, raw_role, actor=actor, operation="escalate_overdue_cases"
    )
    require_permission_or_forbid(
        database,
        role,
        "workflow:escalate",
        actor=actor,
        operation="escalate_overdue_cases",
    )
    if now_override is not None:
        now_ms = parse_iso_ms(now_override)
        if now_ms is None:
            raise ApiError(422, "invalid_request", "now 格式須為含時區之 ISO 8601 時間")
        escalated_at = now_override
    else:
        escalated_at, now_ms = _current_ms()

    escalated_cases: list[dict[str, Any]] = []
    with database.transaction():
        candidates = repository.list_un_escalated_high_cases(database)
        for case_row in candidates:
            status = cast(WorkflowStatus, str(case_row["status"]))
            sla_due_at_ms = int(case_row["sla_due_at_ms"])
            if not is_sla_overdue(sla_due_at_ms, status, now_ms):
                continue
            case_id = str(case_row["case_id"])
            if repository.escalate_case_cas(
                database, case_id=case_id, escalated_at=escalated_at
            ) != 1:
                continue
            repository.insert_audit_log(
                database,
                audit_id=_new_id("aud"),
                case_id=case_id,
                plan_id=None,
                task_id=None,
                action="sla_escalated",
                actor=actor,
                actor_role=role,
                previous_status=status,
                new_status=status,
                reason=reason,
                details={
                    "severity": str(case_row["severity"]),
                    "sla_due_at": str(case_row["sla_due_at"]),
                },
                created_at=escalated_at,
            )
            refreshed = repository.fetch_case(database, case_id)
            if refreshed is not None:
                escalated_cases.append(refreshed)
    return escalated_cases


def recommend_plans_for_case(
    database: Database,
    *,
    raw_role: str | None,
    case_id: str,
    actor: str,
    weights: CoaWeights,
) -> list[dict[str, Any]]:
    role = resolve_role_or_forbid(
        database, raw_role, actor=actor, operation="recommend_plans", case_id=case_id
    )
    require_permission_or_forbid(
        database,
        role,
        "coa:propose",
        actor=actor,
        operation="recommend_plans",
        case_id=case_id,
    )
    proposed_at, _ = _current_ms()
    created_plans: list[dict[str, Any]] = []
    with database.transaction():
        case_row = repository.fetch_case(database, case_id)
        if case_row is None:
            raise ApiError(404, "workflow_not_found", f"找不到工作流案件 {case_id}")
        severity = cast(Severity, str(case_row["severity"]))
        lat = float(case_row["lat"]) if case_row["lat"] is not None else None
        lon = float(case_row["lon"]) if case_row["lon"] is not None else None
        drafts = recommend_action_plans(
            severity, weights=weights, case_lat=lat, case_lon=lon
        )
        for draft in drafts:
            plan_id = _new_id("pln")
            row: dict[str, object] = {
                "plan_id": plan_id,
                "case_id": case_id,
                "action_type": draft.action_type,
                "label": draft.label,
                "time_to_effect_min": draft.time_to_effect_min,
                "coverage_gain": draft.coverage_gain,
                "synthetic_cost": draft.synthetic_cost,
                "risk_score": draft.risk_score,
                "total_score": draft.total_score,
                "approval_level": draft.approval_level,
                "status": "proposed",
                "weights_json": json.dumps(
                    draft.weights.to_dict(),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "factors_json": json.dumps(
                    [f.to_dict() for f in draft.factors],
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "is_synthetic": 1 if draft.is_synthetic else 0,
                "proposed_by": actor,
                "proposed_at": proposed_at,
                "decided_by": None,
                "decided_role": None,
                "decided_at": None,
                "decision_reason": None,
                "task_id": None,
            }
            repository.insert_action_plan(database, row)
            repository.insert_audit_log(
                database,
                audit_id=_new_id("aud"),
                case_id=case_id,
                plan_id=plan_id,
                task_id=None,
                action="plan_proposed",
                actor=actor,
                actor_role=role,
                previous_status=None,
                new_status="proposed",
                reason=f"提出民用行動方案建議：{draft.label}",
                details={
                    "action_type": draft.action_type,
                    "approval_level": draft.approval_level,
                    "severity": severity,
                    "total_score": draft.total_score,
                },
                created_at=proposed_at,
            )
            fetched = repository.fetch_plan(database, plan_id)
            if fetched is not None:
                created_plans.append(fetched)
    return created_plans


def approve_plan(
    database: Database,
    *,
    raw_role: str | None,
    plan_id: str,
    actor: str,
    reason: str,
    assignee: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """硬核准規則：未授權核准必寫入 permission_denied 稽核並回傳 403，絕不建立任務。"""
    role = resolve_role_or_forbid(
        database, raw_role, actor=actor, operation="approve_plan", plan_id=plan_id
    )
    approval_perms: tuple[Permission, ...] = (
        "coa:approve_low",
        "coa:approve_medium",
        "coa:approve_high",
    )
    if not any(has_permission(role, perm) for perm in approval_perms):
        message = f"角色 {role} 無權核准任何行動方案"
        _record_permission_denied(
            database,
            actor=actor,
            actor_role=role,
            reason=message,
            plan_id=plan_id,
            details={
                "operation": "approve_plan",
                "required_permission": "coa:approve_low",
            },
        )
        raise ApiError(403, "permission_denied", message)
    plan_row = repository.fetch_plan(database, plan_id)
    if plan_row is None:
        raise ApiError(404, "workflow_not_found", f"找不到行動方案 {plan_id}")
    case_id = str(plan_row["case_id"])
    approval_level = cast(ApprovalLevel, str(plan_row["approval_level"]))
    required_perm = required_approval_permission(approval_level)

    # 先以獨立提交之交易記錄 permission_denied，再拋出 403；絕不進入任務建立路徑
    require_permission_or_forbid(
        database,
        role,
        required_perm,
        actor=actor,
        operation="approve_plan",
        case_id=case_id,
        plan_id=plan_id,
        extra_details={
            "approval_level": approval_level,
            "action_type": str(plan_row["action_type"]),
        },
    )

    decided_at, _ = _current_ms()
    task_id = _new_id("tsk")
    with database.transaction():
        case_row = repository.fetch_case(database, case_id)
        if case_row is None:
            raise ApiError(404, "workflow_not_found", f"找不到工作流案件 {case_id}")
        current_plan = repository.fetch_plan(database, plan_id)
        if current_plan is None:
            raise ApiError(404, "workflow_not_found", f"找不到行動方案 {plan_id}")
        if str(current_plan["status"]) != "proposed":
            raise ApiError(
                409,
                "workflow_conflict",
                f"行動方案已處置（目前狀態：{current_plan['status']}），不可重複核准",
            )

        task_assignee = assignee if assignee is not None else (
            str(case_row["assignee"]) if case_row["assignee"] is not None else None
        )
        approval_record: dict[str, object] = {
            "case_id": case_id,
            "plan_id": plan_id,
            "action_type": str(current_plan["action_type"]),
            "approval_level": approval_level,
            "decided_by": actor,
            "decided_role": role,
            "decided_at": decided_at,
            "decision_reason": reason,
        }
        # 先建立任務再以 CAS 更新計畫狀態；若 CAS 失敗則整個交易回滾，不留下孤兒任務
        repository.insert_task(
            database,
            task_id=task_id,
            event_id=str(case_row["event_id"]) if case_row["event_id"] is not None else None,
            assignee=task_assignee,
            status="approved",
            approval_record=approval_record,
            created_by=actor,
            created_at=decided_at,
            reason=reason,
        )
        updated = repository.decide_plan_cas(
            database,
            plan_id=plan_id,
            new_status="approved",
            decided_by=actor,
            decided_role=role,
            decided_at=decided_at,
            decision_reason=reason,
            task_id=task_id,
        )
        if updated != 1:
            raise ApiError(409, "workflow_conflict", "行動方案狀態已被其他作業更新")
        repository.insert_audit_log(
            database,
            audit_id=_new_id("aud"),
            case_id=case_id,
            plan_id=plan_id,
            task_id=task_id,
            action="plan_approved",
            actor=actor,
            actor_role=role,
            previous_status="proposed",
            new_status="approved",
            reason=reason,
            details={
                "action_type": str(current_plan["action_type"]),
                "approval_level": approval_level,
                "total_score": float(current_plan["total_score"]),
                "assignee": task_assignee,
            },
            created_at=decided_at,
        )

    plan_after = repository.fetch_plan(database, plan_id)
    task_after = repository.fetch_task(database, task_id)
    if plan_after is None or task_after is None:
        raise RuntimeError("核准行動方案後讀取失敗")
    return plan_after, task_after


def reject_plan(
    database: Database,
    *,
    raw_role: str | None,
    plan_id: str,
    actor: str,
    reason: str,
) -> dict[str, Any]:
    """駁回行動方案：絕不建立 tasks 資料列。"""
    role = resolve_role_or_forbid(
        database, raw_role, actor=actor, operation="reject_plan", plan_id=plan_id
    )
    reject_perms: tuple[Permission, ...] = (
        "coa:propose",
        "coa:approve_low",
        "coa:approve_medium",
        "coa:approve_high",
    )
    if not any(has_permission(role, perm) for perm in reject_perms):
        message = f"角色 {role} 無權駁回任何行動方案"
        _record_permission_denied(
            database,
            actor=actor,
            actor_role=role,
            reason=message,
            plan_id=plan_id,
            details={
                "operation": "reject_plan",
                "required_permission": "coa:propose",
            },
        )
        raise ApiError(403, "permission_denied", message)
    plan_row = repository.fetch_plan(database, plan_id)
    if plan_row is None:
        raise ApiError(404, "workflow_not_found", f"找不到行動方案 {plan_id}")
    case_id = str(plan_row["case_id"])
    approval_level = cast(ApprovalLevel, str(plan_row["approval_level"]))
    required_perm = required_approval_permission(approval_level)
    if not (has_permission(role, "coa:propose") or has_permission(role, required_perm)):
        message = f"角色 {role} 無權駁回行動方案（需 coa:propose 或 {required_perm}）"
        _record_permission_denied(
            database,
            actor=actor,
            actor_role=role,
            reason=message,
            case_id=case_id,
            plan_id=plan_id,
            details={
                "operation": "reject_plan",
                "approval_level": approval_level,
                "required_permission": required_perm,
            },
        )
        raise ApiError(403, "permission_denied", message)

    decided_at, _ = _current_ms()
    with database.transaction():
        current_plan = repository.fetch_plan(database, plan_id)
        if current_plan is None:
            raise ApiError(404, "workflow_not_found", f"找不到行動方案 {plan_id}")
        if str(current_plan["status"]) != "proposed":
            raise ApiError(
                409,
                "workflow_conflict",
                f"行動方案已處置（目前狀態：{current_plan['status']}），不可重複駁回",
            )
        updated = repository.decide_plan_cas(
            database,
            plan_id=plan_id,
            new_status="rejected",
            decided_by=actor,
            decided_role=role,
            decided_at=decided_at,
            decision_reason=reason,
            task_id=None,
        )
        if updated != 1:
            raise ApiError(409, "workflow_conflict", "行動方案狀態已被其他作業更新")
        repository.insert_audit_log(
            database,
            audit_id=_new_id("aud"),
            case_id=case_id,
            plan_id=plan_id,
            task_id=None,
            action="plan_rejected",
            actor=actor,
            actor_role=role,
            previous_status="proposed",
            new_status="rejected",
            reason=reason,
            details={
                "action_type": str(current_plan["action_type"]),
                "approval_level": approval_level,
            },
            created_at=decided_at,
        )

    plan_after = repository.fetch_plan(database, plan_id)
    if plan_after is None:
        raise RuntimeError("駁回行動方案後讀取失敗")
    return plan_after


def update_task_execution(
    database: Database,
    *,
    raw_role: str | None,
    task_id: str,
    target_status: TaskExecutionStatus,
    actor: str,
    result_summary: str,
    assignee: str | None = None,
) -> dict[str, Any]:
    role = resolve_role_or_forbid(
        database, raw_role, actor=actor, operation="update_task_execution", task_id=task_id
    )
    require_permission_or_forbid(
        database,
        role,
        "task:execute",
        actor=actor,
        operation="update_task_execution",
        task_id=task_id,
    )
    updated_at, _ = _current_ms()
    with database.transaction():
        task_row = repository.fetch_task(database, task_id)
        if task_row is None:
            raise ApiError(404, "workflow_not_found", f"找不到任務 {task_id}")
        current_status = cast(TaskExecutionStatus, str(task_row["status"]))
        try:
            validate_task_execution_transition(current_status, target_status)
        except InvalidWorkflowTransitionError as exc:
            raise ApiError(409, "invalid_workflow_transition", str(exc)) from None

        next_assignee = assignee if assignee is not None else (
            str(task_row["assignee"]) if task_row["assignee"] is not None else None
        )
        updated = repository.update_task_status_cas(
            database,
            task_id=task_id,
            expected_status=current_status,
            new_status=target_status,
            updated_at=updated_at,
            assignee=next_assignee,
        )
        if updated != 1:
            raise ApiError(409, "workflow_conflict", "任務狀態已被其他作業更新")

        linked_plan = repository.fetch_plan_by_task_id(database, task_id)
        case_id = str(linked_plan["case_id"]) if linked_plan is not None else None
        plan_id = str(linked_plan["plan_id"]) if linked_plan is not None else None
        repository.insert_audit_log(
            database,
            audit_id=_new_id("aud"),
            case_id=case_id,
            plan_id=plan_id,
            task_id=task_id,
            action="task_execution_updated",
            actor=actor,
            actor_role=role,
            previous_status=current_status,
            new_status=target_status,
            reason=result_summary,
            details={
                "execution_status": target_status,
                "result_summary": result_summary,
                "assignee": next_assignee,
            },
            created_at=updated_at,
        )

    refreshed = repository.fetch_task(database, task_id)
    if refreshed is None:
        raise RuntimeError("任務更新後讀取失敗")
    return refreshed


def list_audit_checked(
    database: Database,
    *,
    raw_role: str | None,
    case_id: str | None,
    action: repository.AuditAction | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    role = resolve_role_or_forbid(
        database, raw_role, actor="reader", operation="list_audit", case_id=case_id
    )
    require_permission_or_forbid(
        database,
        role,
        "audit:read",
        actor="reader",
        operation="list_audit",
        case_id=case_id,
    )
    with database.snapshot():
        return repository.list_audit_logs(
            database, case_id=case_id, action=action, limit=limit, offset=offset
        )
