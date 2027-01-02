"""M7 決策工作流、行動方案與不可變稽核紀錄資料存取層（SQLite + PostgreSQL）。"""

from __future__ import annotations

import json
from typing import Any, Literal

from api.db import Database
from api.workflow.state_machine import DismissalReasonCode, Severity, TaskExecutionStatus, WorkflowStatus

AuditAction = Literal[
    "case_created",
    "status_transition",
    "sla_escalated",
    "plan_proposed",
    "plan_approved",
    "plan_rejected",
    "task_execution_updated",
    "permission_denied",
]

PlanStatus = Literal["proposed", "approved", "rejected"]

_CASE_COLUMNS = (
    "case_id, event_id, track_id, title, severity, status, assignee,"
    " dismissal_reason_code, lat, lon, source, station, position_at, age_s,"
    " sla_due_at, sla_due_at_ms, escalated, escalated_at,"
    " created_by, created_at, updated_at"
)

_PLAN_COLUMNS = (
    "plan_id, case_id, action_type, label, time_to_effect_min, coverage_gain,"
    " synthetic_cost, risk_score, total_score, approval_level, status,"
    " weights_json, factors_json, is_synthetic, proposed_by, proposed_at,"
    " decided_by, decided_role, decided_at, decision_reason, task_id"
)

_TASK_COLUMNS = (
    "task_id, event_id, asset_id, assignee, status, approval_record_json,"
    " created_by, created_at, updated_at, reason, schema_version"
)

_AUDIT_COLUMNS = (
    "audit_id, case_id, plan_id, task_id, action, actor, actor_role,"
    " previous_status, new_status, reason, details_json, created_at"
)


def event_exists(database: Database, event_id: str) -> bool:
    rows = database.fetch_all("SELECT 1 AS present FROM events WHERE event_id = ?", (event_id,))
    return bool(rows)


def insert_case(database: Database, row: dict[str, object]) -> None:
    database.execute(
        f"INSERT INTO workflow_cases ({_CASE_COLUMNS}) VALUES ("
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            row["case_id"],
            row["event_id"],
            row["track_id"],
            row["title"],
            row["severity"],
            row["status"],
            row["assignee"],
            row["dismissal_reason_code"],
            row["lat"],
            row["lon"],
            row["source"],
            row["station"],
            row["position_at"],
            row["age_s"],
            row["sla_due_at"],
            row["sla_due_at_ms"],
            row["escalated"],
            row["escalated_at"],
            row["created_by"],
            row["created_at"],
            row["updated_at"],
        ),
    )


def fetch_case(database: Database, case_id: str) -> dict[str, Any] | None:
    rows = database.fetch_all(
        f"SELECT {_CASE_COLUMNS} FROM workflow_cases WHERE case_id = ?",
        (case_id,),
    )
    return rows[0] if rows else None


def list_cases(
    database: Database,
    *,
    status: WorkflowStatus | None = None,
    severity: Severity | None = None,
    escalated_only: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if severity is not None:
        clauses.append("severity = ?")
        params.append(severity)
    if escalated_only:
        clauses.append("escalated = 1")
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    total = int(
        database.fetch_all(f"SELECT COUNT(*) AS total FROM workflow_cases{where}", params)[0][
            "total"
        ]
    )
    rows = database.fetch_all(
        f"SELECT {_CASE_COLUMNS} FROM workflow_cases{where}"
        " ORDER BY created_at DESC, case_id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    return rows, total


def transition_case_cas(
    database: Database,
    *,
    case_id: str,
    expected_status: WorkflowStatus,
    new_status: WorkflowStatus,
    assignee: str | None,
    dismissal_reason_code: DismissalReasonCode | None,
    updated_at: str,
) -> int:
    return database.execute(
        "UPDATE workflow_cases SET status = ?, assignee = ?, dismissal_reason_code = ?,"
        " updated_at = ? WHERE case_id = ? AND status = ?",
        (new_status, assignee, dismissal_reason_code, updated_at, case_id, expected_status),
    )


def list_un_escalated_high_cases(database: Database) -> list[dict[str, Any]]:
    return database.fetch_all(
        f"SELECT {_CASE_COLUMNS} FROM workflow_cases"
        " WHERE escalated = 0 AND severity = 'high'"
        " AND status NOT IN ('resolved', 'dismissed')"
        " ORDER BY sla_due_at_ms ASC, case_id ASC"
    )


def escalate_case_cas(
    database: Database,
    *,
    case_id: str,
    escalated_at: str,
) -> int:
    return database.execute(
        "UPDATE workflow_cases SET escalated = 1, escalated_at = ?, updated_at = ?"
        " WHERE case_id = ? AND escalated = 0 AND status NOT IN ('resolved', 'dismissed')",
        (escalated_at, escalated_at, case_id),
    )


def insert_action_plan(database: Database, row: dict[str, object]) -> None:
    database.execute(
        f"INSERT INTO action_plans ({_PLAN_COLUMNS}) VALUES ("
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            row["plan_id"],
            row["case_id"],
            row["action_type"],
            row["label"],
            row["time_to_effect_min"],
            row["coverage_gain"],
            row["synthetic_cost"],
            row["risk_score"],
            row["total_score"],
            row["approval_level"],
            row["status"],
            row["weights_json"],
            row["factors_json"],
            row["is_synthetic"],
            row["proposed_by"],
            row["proposed_at"],
            row["decided_by"],
            row["decided_role"],
            row["decided_at"],
            row["decision_reason"],
            row["task_id"],
        ),
    )


def fetch_plan(database: Database, plan_id: str) -> dict[str, Any] | None:
    rows = database.fetch_all(
        f"SELECT {_PLAN_COLUMNS} FROM action_plans WHERE plan_id = ?",
        (plan_id,),
    )
    return rows[0] if rows else None


def fetch_plan_by_task_id(database: Database, task_id: str) -> dict[str, Any] | None:
    rows = database.fetch_all(
        f"SELECT {_PLAN_COLUMNS} FROM action_plans WHERE task_id = ?",
        (task_id,),
    )
    return rows[0] if rows else None


def list_plans_for_case(database: Database, case_id: str) -> list[dict[str, Any]]:
    return database.fetch_all(
        f"SELECT {_PLAN_COLUMNS} FROM action_plans WHERE case_id = ?"
        " ORDER BY total_score DESC, plan_id ASC",
        (case_id,),
    )


def decide_plan_cas(
    database: Database,
    *,
    plan_id: str,
    new_status: Literal["approved", "rejected"],
    decided_by: str,
    decided_role: str,
    decided_at: str,
    decision_reason: str,
    task_id: str | None,
) -> int:
    return database.execute(
        "UPDATE action_plans SET status = ?, decided_by = ?, decided_role = ?,"
        " decided_at = ?, decision_reason = ?, task_id = ?"
        " WHERE plan_id = ? AND status = 'proposed'",
        (
            new_status,
            decided_by,
            decided_role,
            decided_at,
            decision_reason,
            task_id,
            plan_id,
        ),
    )


def insert_task(
    database: Database,
    *,
    task_id: str,
    event_id: str | None,
    assignee: str | None,
    status: TaskExecutionStatus,
    approval_record: dict[str, object],
    created_by: str,
    created_at: str,
    reason: str,
) -> None:
    database.execute(
        f"INSERT INTO tasks ({_TASK_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            task_id,
            event_id,
            None,
            assignee,
            status,
            json.dumps(approval_record, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            created_by,
            created_at,
            created_at,
            reason,
            1,
        ),
    )


def fetch_task(database: Database, task_id: str) -> dict[str, Any] | None:
    rows = database.fetch_all(f"SELECT {_TASK_COLUMNS} FROM tasks WHERE task_id = ?", (task_id,))
    return rows[0] if rows else None


def fetch_tasks_for_case(database: Database, case_id: str) -> list[dict[str, Any]]:
    return database.fetch_all(
        "SELECT t.task_id, t.event_id, t.asset_id, t.assignee, t.status,"
        " t.approval_record_json, t.created_by, t.created_at, t.updated_at,"
        " t.reason, t.schema_version"
        " FROM tasks t JOIN action_plans p ON p.task_id = t.task_id"
        " WHERE p.case_id = ?"
        " ORDER BY t.created_at ASC, t.task_id ASC",
        (case_id,),
    )


def update_task_status_cas(
    database: Database,
    *,
    task_id: str,
    expected_status: TaskExecutionStatus,
    new_status: TaskExecutionStatus,
    updated_at: str,
    assignee: str | None,
) -> int:
    return database.execute(
        "UPDATE tasks SET status = ?, assignee = ?, updated_at = ?"
        " WHERE task_id = ? AND status = ?",
        (new_status, assignee, updated_at, task_id, expected_status),
    )


def insert_audit_log(
    database: Database,
    *,
    audit_id: str,
    case_id: str | None,
    plan_id: str | None,
    task_id: str | None,
    action: AuditAction,
    actor: str,
    actor_role: str,
    previous_status: str | None,
    new_status: str | None,
    reason: str,
    details: dict[str, object],
    created_at: str,
) -> None:
    """純 INSERT 寫入不可變之工作流稽核紀錄（workflow_audit_log 為 append-only）。"""
    database.execute(
        f"INSERT INTO workflow_audit_log ({_AUDIT_COLUMNS}) VALUES ("
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            audit_id,
            case_id,
            plan_id,
            task_id,
            action,
            actor,
            actor_role,
            previous_status,
            new_status,
            reason,
            json.dumps(details, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            created_at,
        ),
    )


def list_audit_logs(
    database: Database,
    *,
    case_id: str | None = None,
    action: AuditAction | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    clauses: list[str] = []
    params: list[object] = []
    if case_id is not None:
        clauses.append("case_id = ?")
        params.append(case_id)
    if action is not None:
        clauses.append("action = ?")
        params.append(action)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    total = int(
        database.fetch_all(f"SELECT COUNT(*) AS total FROM workflow_audit_log{where}", params)[0][
            "total"
        ]
    )
    rows = database.fetch_all(
        f"SELECT {_AUDIT_COLUMNS} FROM workflow_audit_log{where}"
        " ORDER BY created_at ASC, audit_id ASC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    return rows, total
