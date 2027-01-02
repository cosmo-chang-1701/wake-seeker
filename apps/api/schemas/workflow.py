"""M7 輕量 RBAC、決策工作流、民用行動方案（COA）與不可變稽核之嚴格 API Schema。"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from api.pipeline.messages import is_storable_text
from api.workflow.coa import ActionType
from api.workflow.rbac import ApprovalLevel, Permission, RbacRole
from api.workflow.repository import AuditAction, PlanStatus
from api.workflow.state_machine import (
    DismissalReasonCode,
    Severity,
    TaskExecutionStatus,
    WorkflowStatus,
)

_ACTOR_MAX_LENGTH = 120
_REASON_MAX_LENGTH = 500
_TITLE_MAX_LENGTH = 200


def _clean_text(value: str) -> str:
    if not is_storable_text(value):
        raise ValueError("文字不得含 NUL 或落單 surrogate")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("文字不可為空白")
    return cleaned


class RolePermissionsResponse(BaseModel):
    role: RbacRole
    permissions: list[Permission]


class RbacMatrixResponse(BaseModel):
    roles: list[RolePermissionsResponse]
    all_permissions: list[Permission]


class CoaWeightsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    coverage_weight: float = Field(default=0.35, ge=0.0, le=100.0)
    speed_weight: float = Field(default=0.25, ge=0.0, le=100.0)
    cost_weight: float = Field(default=0.20, ge=0.0, le=100.0)
    risk_weight: float = Field(default=0.20, ge=0.0, le=100.0)

    @field_validator("coverage_weight", "speed_weight", "cost_weight", "risk_weight")
    @classmethod
    def _finite_non_negative(cls, value: float) -> float:
        if not math.isfinite(value) or value < 0.0:
            raise ValueError("權重必須為非負有限數值")
        return value

    @model_validator(mode="after")
    def _positive_sum(self) -> CoaWeightsInput:
        total = (
            self.coverage_weight
            + self.speed_weight
            + self.cost_weight
            + self.risk_weight
        )
        if not math.isfinite(total) or total <= 0.0:
            raise ValueError("權重總和必須大於 0")
        return self


class CoaWeightsResponse(BaseModel):
    coverage_weight: float
    speed_weight: float
    cost_weight: float
    risk_weight: float


class PlanFactorResponse(BaseModel):
    name: str
    raw_value: float
    normalized_value: float
    weight: float
    contribution: float
    note: str


class CreateWorkflowCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=_TITLE_MAX_LENGTH)
    severity: Severity
    source: str = Field(min_length=1, max_length=64)
    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    event_id: str | None = Field(default=None, max_length=64)
    track_id: str | None = Field(default=None, max_length=64)
    assignee: str | None = Field(default=None, max_length=_ACTOR_MAX_LENGTH)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    station: str | None = Field(default=None, max_length=64)
    position_at: str | None = Field(default=None, max_length=64)
    age_s: float | None = Field(default=None, ge=0.0)
    sla_due_at: str | None = Field(default=None, max_length=64)

    @field_validator("title", "source", "actor")
    @classmethod
    def _validate_required_text(cls, value: str) -> str:
        return _clean_text(value)

    @field_validator("event_id", "track_id", "assignee", "station", "position_at", "sla_due_at")
    @classmethod
    def _validate_optional_text(cls, value: str | None) -> str | None:
        return _clean_text(value) if value is not None else None

    @field_validator("lat", "lon", "age_s")
    @classmethod
    def _validate_optional_finite_float(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("數值必須為有限浮點數")
        return value


class WorkflowCaseResponse(BaseModel):
    case_id: str
    event_id: str | None
    track_id: str | None
    title: str
    severity: Severity
    status: WorkflowStatus
    assignee: str | None
    dismissal_reason_code: DismissalReasonCode | None
    lat: float | None
    lon: float | None
    source: str
    station: str | None
    position_at: str | None
    age_s: float | None
    sla_due_at: str
    sla_due_at_ms: int
    sla_overdue: bool
    escalated: bool
    escalated_at: str | None
    created_by: str
    created_at: str
    updated_at: str


class TransitionCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: Literal["triaged", "assigned", "monitoring", "resolved", "dismissed"]
    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    reason: str = Field(min_length=1, max_length=_REASON_MAX_LENGTH)
    expected_status: WorkflowStatus | None = None
    assignee: str | None = Field(default=None, max_length=_ACTOR_MAX_LENGTH)
    dismissal_reason_code: DismissalReasonCode | None = None

    @field_validator("actor", "reason")
    @classmethod
    def _validate_required_text(cls, value: str) -> str:
        return _clean_text(value)

    @field_validator("assignee")
    @classmethod
    def _validate_optional_text(cls, value: str | None) -> str | None:
        return _clean_text(value) if value is not None else None


class EscalateSlaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    reason: str = Field(
        default="高嚴重度案件超過 SLA 時限，執行升級通知",
        min_length=1,
        max_length=_REASON_MAX_LENGTH,
    )
    now: str | None = Field(default=None, max_length=64)

    @field_validator("actor", "reason")
    @classmethod
    def _validate_required_text(cls, value: str) -> str:
        return _clean_text(value)


class EscalateSlaResponse(BaseModel):
    escalated_count: int
    cases: list[WorkflowCaseResponse]


class RecommendPlansRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    weights: CoaWeightsInput = Field(default_factory=CoaWeightsInput)

    @field_validator("actor")
    @classmethod
    def _validate_actor(cls, value: str) -> str:
        return _clean_text(value)


class ActionPlanResponse(BaseModel):
    plan_id: str
    case_id: str
    action_type: ActionType
    label: str
    time_to_effect_min: float
    coverage_gain: float
    synthetic_cost: float
    risk_score: float
    total_score: float
    approval_level: ApprovalLevel
    status: PlanStatus
    weights: CoaWeightsResponse
    factors: list[PlanFactorResponse]
    is_synthetic: bool
    proposed_by: str
    proposed_at: str
    decided_by: str | None
    decided_role: str | None
    decided_at: str | None
    decision_reason: str | None
    task_id: str | None


class RecommendPlansResponse(BaseModel):
    case_id: str
    plans: list[ActionPlanResponse]


class ApprovePlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    reason: str = Field(min_length=1, max_length=_REASON_MAX_LENGTH)
    assignee: str | None = Field(default=None, max_length=_ACTOR_MAX_LENGTH)

    @field_validator("actor", "reason")
    @classmethod
    def _validate_required_text(cls, value: str) -> str:
        return _clean_text(value)

    @field_validator("assignee")
    @classmethod
    def _validate_optional_text(cls, value: str | None) -> str | None:
        return _clean_text(value) if value is not None else None


class RejectPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    reason: str = Field(min_length=1, max_length=_REASON_MAX_LENGTH)

    @field_validator("actor", "reason")
    @classmethod
    def _validate_required_text(cls, value: str) -> str:
        return _clean_text(value)


class TaskApprovalRecordResponse(BaseModel):
    case_id: str | None = None
    plan_id: str | None = None
    action_type: str | None = None
    approval_level: str | None = None
    decided_by: str | None = None
    decided_role: str | None = None
    decided_at: str | None = None
    decision_reason: str | None = None


class WorkflowTaskResponse(BaseModel):
    task_id: str
    event_id: str | None
    asset_id: str | None
    assignee: str | None
    status: TaskExecutionStatus
    approval_record: TaskApprovalRecordResponse | None
    created_by: str
    created_at: str
    updated_at: str
    reason: str
    schema_version: int


class ApprovePlanResponse(BaseModel):
    plan: ActionPlanResponse
    task: WorkflowTaskResponse


class UpdateTaskExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: TaskExecutionStatus
    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    result_summary: str = Field(min_length=1, max_length=_REASON_MAX_LENGTH)
    assignee: str | None = Field(default=None, max_length=_ACTOR_MAX_LENGTH)

    @field_validator("actor", "result_summary")
    @classmethod
    def _validate_required_text(cls, value: str) -> str:
        return _clean_text(value)

    @field_validator("assignee")
    @classmethod
    def _validate_optional_text(cls, value: str | None) -> str | None:
        return _clean_text(value) if value is not None else None


class WorkflowAuditDetailsResponse(BaseModel):
    """具名工作流稽核細節模型，確保 OpenAPI 零 additionalProperties: true。"""

    operation: str | None = None
    raw_role: str | None = None
    required_permission: str | None = None
    severity: str | None = None
    sla_due_at: str | None = None
    assignee: str | None = None
    dismissal_reason_code: str | None = None
    action_type: str | None = None
    approval_level: str | None = None
    total_score: float | None = None
    execution_status: str | None = None
    result_summary: str | None = None


class WorkflowAuditEntryResponse(BaseModel):
    audit_id: str
    case_id: str | None
    plan_id: str | None
    task_id: str | None
    action: AuditAction
    actor: str
    actor_role: str
    previous_status: str | None
    new_status: str | None
    reason: str
    details: WorkflowAuditDetailsResponse
    created_at: str


class WorkflowCaseDetailResponse(BaseModel):
    case: WorkflowCaseResponse
    plans: list[ActionPlanResponse]
    tasks: list[WorkflowTaskResponse]
    audit: list[WorkflowAuditEntryResponse]
