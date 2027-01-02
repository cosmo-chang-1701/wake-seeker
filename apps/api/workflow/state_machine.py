"""M7 決策工作流狀態機與 SLA 逾期判斷。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal

from api.pipeline.timeutil import format_ms

WorkflowStatus = Literal["new", "triaged", "assigned", "monitoring", "resolved", "dismissed"]
Severity = Literal["low", "medium", "high"]
DismissalReasonCode = Literal[
    "false_alarm",
    "known_traffic",
    "sensor_artifact",
    "duplicate_event",
    "other",
]
TaskExecutionStatus = Literal["draft", "approved", "in_progress", "completed", "cancelled"]

TERMINAL_WORKFLOW_STATUSES: Final[frozenset[WorkflowStatus]] = frozenset(
    {"resolved", "dismissed"}
)

VALID_DISMISSAL_REASON_CODES: Final[frozenset[DismissalReasonCode]] = frozenset(
    {"false_alarm", "known_traffic", "sensor_artifact", "duplicate_event", "other"}
)

ALLOWED_WORKFLOW_TRANSITIONS: Final[Mapping[WorkflowStatus, frozenset[WorkflowStatus]]] = {
    "new": frozenset({"triaged", "dismissed"}),
    "triaged": frozenset({"assigned", "monitoring", "dismissed"}),
    "assigned": frozenset({"monitoring", "resolved", "dismissed"}),
    "monitoring": frozenset({"assigned", "resolved", "dismissed"}),
    "resolved": frozenset(),
    "dismissed": frozenset(),
}

ALLOWED_TASK_EXECUTION_TRANSITIONS: Final[
    Mapping[TaskExecutionStatus, frozenset[TaskExecutionStatus]]
] = {
    "draft": frozenset(),
    "approved": frozenset({"in_progress", "completed", "cancelled"}),
    "in_progress": frozenset({"completed", "cancelled"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
}

DEFAULT_SLA_MINUTES: Final[Mapping[Severity, int]] = {
    "high": 15,
    "medium": 60,
    "low": 240,
}

_MS_PER_MINUTE: Final[int] = 60_000


class InvalidWorkflowTransitionError(Exception):
    """不允許的狀態轉移（由服務層對應為 HTTP 409 invalid_workflow_transition）。"""


def validate_transition(
    current_status: WorkflowStatus,
    target_status: WorkflowStatus,
    *,
    dismissal_reason_code: DismissalReasonCode | None = None,
) -> None:
    """驗證工作流狀態轉移與結案駁回原因碼契約。"""
    allowed = ALLOWED_WORKFLOW_TRANSITIONS[current_status]
    if target_status not in allowed:
        raise InvalidWorkflowTransitionError(
            f"不允許將工作流案件從 {current_status} 轉移至 {target_status}"
        )
    if target_status == "dismissed":
        if dismissal_reason_code is None:
            raise ValueError("轉移至 dismissed 狀態必須提供 dismissal_reason_code")
        if dismissal_reason_code not in VALID_DISMISSAL_REASON_CODES:
            raise ValueError(f"無效的 dismissal_reason_code：{dismissal_reason_code}")
    elif dismissal_reason_code is not None:
        raise ValueError("僅有轉移至 dismissed 狀態時才可指定 dismissal_reason_code")


def validate_task_execution_transition(
    current_status: TaskExecutionStatus,
    target_status: TaskExecutionStatus,
) -> None:
    allowed = ALLOWED_TASK_EXECUTION_TRANSITIONS[current_status]
    if target_status not in allowed:
        raise InvalidWorkflowTransitionError(
            f"不允許將任務執行狀態從 {current_status} 轉移至 {target_status}"
        )


def compute_sla_due(created_at_ms: int, severity: Severity) -> tuple[str, int]:
    """依嚴重度計算 SLA 期限（ISO UTC 字串與 epoch 毫秒）。"""
    due_ms = created_at_ms + DEFAULT_SLA_MINUTES[severity] * _MS_PER_MINUTE
    return format_ms(due_ms), due_ms


def is_sla_overdue(sla_due_at_ms: int, status: WorkflowStatus, now_ms: int) -> bool:
    """已終結案件（resolved／dismissed）不再判定為 SLA 逾期。"""
    if status in TERMINAL_WORKFLOW_STATUSES:
        return False
    return now_ms > sla_due_at_ms
