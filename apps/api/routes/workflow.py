"""M7 輕量 RBAC、決策工作流狀態機與民用行動方案（COA）端點。

X-Actor-Role 標頭直接自 FastAPI Request 讀取，避免 OpenAPI 產生 header 參數，
以維持嚴格的產生器契約相容性。
"""

from __future__ import annotations

import json
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Path, Query, Request

from api.db import Database
from api.dependencies import get_database
from api.errors import ApiError, error_responses
from api.pipeline.timeutil import now_text, parse_iso_ms
from api.schemas.common import ItemList
from api.schemas.workflow import (
    ActionPlanResponse,
    ApprovePlanRequest,
    ApprovePlanResponse,
    CoaWeightsResponse,
    CreateWorkflowCaseRequest,
    EscalateSlaRequest,
    EscalateSlaResponse,
    PlanFactorResponse,
    RbacMatrixResponse,
    RecommendPlansRequest,
    RecommendPlansResponse,
    RejectPlanRequest,
    RolePermissionsResponse,
    TaskApprovalRecordResponse,
    TransitionCaseRequest,
    UpdateTaskExecutionRequest,
    WorkflowAuditDetailsResponse,
    WorkflowAuditEntryResponse,
    WorkflowCaseDetailResponse,
    WorkflowCaseResponse,
    WorkflowTaskResponse,
)
from api.workflow import (
    ALL_PERMISSIONS,
    ALL_ROLES,
    ActionType,
    ApprovalLevel,
    AuditAction,
    CoaWeights,
    DismissalReasonCode,
    PlanStatus,
    Severity,
    TaskExecutionStatus,
    WorkflowStatus,
    approve_plan,
    create_case,
    escalate_overdue_cases,
    get_case_detail,
    is_sla_overdue,
    list_audit_checked,
    list_cases_checked,
    list_role_permissions,
    parse_actor_role,
    recommend_plans_for_case,
    reject_plan,
    transition_case,
    update_task_execution,
)

router = APIRouter()

_DatabaseDependency = Annotated[Database, Depends(get_database, scope="function")]
_CaseId = Annotated[str, Path(pattern=r"^cas-[0-9a-f]{16}$")]
_PlanId = Annotated[str, Path(pattern=r"^pln-[0-9a-f]{16}$")]
_TaskId = Annotated[str, Path(pattern=r"^tsk-[0-9a-f]{16}$")]
_MAX_OFFSET = 2**63 - 1
_PageLimit = Annotated[int, Query(ge=1, le=1000)]
_PageOffset = Annotated[int, Query(ge=0, le=_MAX_OFFSET)]


def _role_header(request: Request) -> str | None:
    return request.headers.get("X-Actor-Role")


def _now_ms() -> int:
    ms = parse_iso_ms(now_text())
    return ms if ms is not None else 0


def _to_case_response(row: dict[str, Any], *, now_ms: int) -> WorkflowCaseResponse:
    status = cast(WorkflowStatus, str(row["status"]))
    sla_due_at_ms = int(row["sla_due_at_ms"])
    return WorkflowCaseResponse(
        case_id=str(row["case_id"]),
        event_id=str(row["event_id"]) if row["event_id"] is not None else None,
        track_id=str(row["track_id"]) if row["track_id"] is not None else None,
        title=str(row["title"]),
        severity=cast(Severity, str(row["severity"])),
        status=status,
        assignee=str(row["assignee"]) if row["assignee"] is not None else None,
        dismissal_reason_code=(
            cast(DismissalReasonCode, str(row["dismissal_reason_code"]))
            if row["dismissal_reason_code"] is not None
            else None
        ),
        lat=float(row["lat"]) if row["lat"] is not None else None,
        lon=float(row["lon"]) if row["lon"] is not None else None,
        source=str(row["source"]),
        station=str(row["station"]) if row["station"] is not None else None,
        position_at=str(row["position_at"]) if row["position_at"] is not None else None,
        age_s=float(row["age_s"]) if row["age_s"] is not None else None,
        sla_due_at=str(row["sla_due_at"]),
        sla_due_at_ms=sla_due_at_ms,
        sla_overdue=is_sla_overdue(sla_due_at_ms, status, now_ms),
        escalated=bool(row["escalated"]),
        escalated_at=str(row["escalated_at"]) if row["escalated_at"] is not None else None,
        created_by=str(row["created_by"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _to_plan_response(row: dict[str, Any]) -> ActionPlanResponse:
    weights_raw = json.loads(str(row["weights_json"]))
    factors_raw = json.loads(str(row["factors_json"]))
    return ActionPlanResponse(
        plan_id=str(row["plan_id"]),
        case_id=str(row["case_id"]),
        action_type=cast(ActionType, str(row["action_type"])),
        label=str(row["label"]),
        time_to_effect_min=float(row["time_to_effect_min"]),
        coverage_gain=float(row["coverage_gain"]),
        synthetic_cost=float(row["synthetic_cost"]),
        risk_score=float(row["risk_score"]),
        total_score=float(row["total_score"]),
        approval_level=cast(ApprovalLevel, str(row["approval_level"])),
        status=cast(PlanStatus, str(row["status"])),
        weights=CoaWeightsResponse(
            coverage_weight=float(weights_raw["coverage_weight"]),
            speed_weight=float(weights_raw["speed_weight"]),
            cost_weight=float(weights_raw["cost_weight"]),
            risk_weight=float(weights_raw["risk_weight"]),
        ),
        factors=[
            PlanFactorResponse(
                name=str(item["name"]),
                raw_value=float(item["raw_value"]),
                normalized_value=float(item["normalized_value"]),
                weight=float(item["weight"]),
                contribution=float(item["contribution"]),
                note=str(item["note"]),
            )
            for item in factors_raw
        ],
        is_synthetic=bool(row["is_synthetic"]),
        proposed_by=str(row["proposed_by"]),
        proposed_at=str(row["proposed_at"]),
        decided_by=str(row["decided_by"]) if row["decided_by"] is not None else None,
        decided_role=str(row["decided_role"]) if row["decided_role"] is not None else None,
        decided_at=str(row["decided_at"]) if row["decided_at"] is not None else None,
        decision_reason=(
            str(row["decision_reason"]) if row["decision_reason"] is not None else None
        ),
        task_id=str(row["task_id"]) if row["task_id"] is not None else None,
    )


def _to_task_response(row: dict[str, Any]) -> WorkflowTaskResponse:
    raw_approval = row["approval_record_json"]
    approval_record: TaskApprovalRecordResponse | None = None
    if raw_approval is not None:
        parsed = json.loads(str(raw_approval))
        if isinstance(parsed, dict):
            approval_record = TaskApprovalRecordResponse(
                case_id=str(parsed["case_id"]) if parsed.get("case_id") is not None else None,
                plan_id=str(parsed["plan_id"]) if parsed.get("plan_id") is not None else None,
                action_type=(
                    str(parsed["action_type"]) if parsed.get("action_type") is not None else None
                ),
                approval_level=(
                    str(parsed["approval_level"])
                    if parsed.get("approval_level") is not None
                    else None
                ),
                decided_by=(
                    str(parsed["decided_by"]) if parsed.get("decided_by") is not None else None
                ),
                decided_role=(
                    str(parsed["decided_role"])
                    if parsed.get("decided_role") is not None
                    else None
                ),
                decided_at=(
                    str(parsed["decided_at"]) if parsed.get("decided_at") is not None else None
                ),
                decision_reason=(
                    str(parsed["decision_reason"])
                    if parsed.get("decision_reason") is not None
                    else None
                ),
            )
    return WorkflowTaskResponse(
        task_id=str(row["task_id"]),
        event_id=str(row["event_id"]) if row["event_id"] is not None else None,
        asset_id=str(row["asset_id"]) if row["asset_id"] is not None else None,
        assignee=str(row["assignee"]) if row["assignee"] is not None else None,
        status=cast(TaskExecutionStatus, str(row["status"])),
        approval_record=approval_record,
        created_by=str(row["created_by"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        reason=str(row["reason"]),
        schema_version=int(row["schema_version"]),
    )


def _to_audit_response(row: dict[str, Any]) -> WorkflowAuditEntryResponse:
    raw = json.loads(str(row["details_json"]))
    details_map = raw if isinstance(raw, dict) else {}
    total_score_raw = details_map.get("total_score")
    details = WorkflowAuditDetailsResponse(
        operation=(
            str(details_map["operation"]) if details_map.get("operation") is not None else None
        ),
        raw_role=(
            str(details_map["raw_role"]) if details_map.get("raw_role") is not None else None
        ),
        required_permission=(
            str(details_map["required_permission"])
            if details_map.get("required_permission") is not None
            else None
        ),
        severity=(
            str(details_map["severity"]) if details_map.get("severity") is not None else None
        ),
        sla_due_at=(
            str(details_map["sla_due_at"]) if details_map.get("sla_due_at") is not None else None
        ),
        assignee=(
            str(details_map["assignee"]) if details_map.get("assignee") is not None else None
        ),
        dismissal_reason_code=(
            str(details_map["dismissal_reason_code"])
            if details_map.get("dismissal_reason_code") is not None
            else None
        ),
        action_type=(
            str(details_map["action_type"]) if details_map.get("action_type") is not None else None
        ),
        approval_level=(
            str(details_map["approval_level"])
            if details_map.get("approval_level") is not None
            else None
        ),
        total_score=float(total_score_raw) if total_score_raw is not None else None,
        execution_status=(
            str(details_map["execution_status"])
            if details_map.get("execution_status") is not None
            else None
        ),
        result_summary=(
            str(details_map["result_summary"])
            if details_map.get("result_summary") is not None
            else None
        ),
    )
    return WorkflowAuditEntryResponse(
        audit_id=str(row["audit_id"]),
        case_id=str(row["case_id"]) if row["case_id"] is not None else None,
        plan_id=str(row["plan_id"]) if row["plan_id"] is not None else None,
        task_id=str(row["task_id"]) if row["task_id"] is not None else None,
        action=cast(AuditAction, str(row["action"])),
        actor=str(row["actor"]),
        actor_role=str(row["actor_role"]),
        previous_status=(
            str(row["previous_status"]) if row["previous_status"] is not None else None
        ),
        new_status=str(row["new_status"]) if row["new_status"] is not None else None,
        reason=str(row["reason"]),
        details=details,
        created_at=str(row["created_at"]),
    )


@router.get(
    "/workflow/rbac/matrix",
    response_model=RbacMatrixResponse,
    responses=error_responses("host_not_allowed", "permission_denied", "internal_error"),
)
def get_rbac_matrix(request: Request) -> RbacMatrixResponse:
    raw_role = _role_header(request)
    if raw_role is not None:
        try:
            parse_actor_role(raw_role)
        except ValueError as exc:
            raise ApiError(403, "permission_denied", str(exc)) from None
    return RbacMatrixResponse(
        roles=[
            RolePermissionsResponse(role=role, permissions=list(list_role_permissions(role)))
            for role in ALL_ROLES
        ],
        all_permissions=list(ALL_PERMISSIONS),
    )


@router.post(
    "/workflow/cases",
    status_code=201,
    response_model=WorkflowCaseResponse,
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "event_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def create_workflow_case(
    request: Request,
    body: CreateWorkflowCaseRequest,
    database: _DatabaseDependency,
) -> WorkflowCaseResponse:
    row = create_case(
        database,
        raw_role=_role_header(request),
        actor=body.actor,
        title=body.title,
        severity=body.severity,
        source=body.source,
        event_id=body.event_id,
        track_id=body.track_id,
        assignee=body.assignee,
        lat=body.lat,
        lon=body.lon,
        station=body.station,
        position_at=body.position_at,
        age_s=body.age_s,
        sla_due_at_override=body.sla_due_at,
    )
    return _to_case_response(row, now_ms=_now_ms())


@router.get(
    "/workflow/cases",
    response_model=ItemList[WorkflowCaseResponse],
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def list_workflow_cases(
    request: Request,
    database: _DatabaseDependency,
    status: WorkflowStatus | None = None,
    severity: Severity | None = None,
    escalated_only: bool = False,
    limit: _PageLimit = 100,
    offset: _PageOffset = 0,
) -> ItemList[WorkflowCaseResponse]:
    rows, total, now_ms = list_cases_checked(
        database,
        raw_role=_role_header(request),
        status=status,
        severity=severity,
        escalated_only=escalated_only,
        limit=limit,
        offset=offset,
    )
    return ItemList(items=[_to_case_response(row, now_ms=now_ms) for row in rows], total=total)


@router.post(
    "/workflow/cases/escalate-sla",
    response_model=EscalateSlaResponse,
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def escalate_sla_overdue(
    request: Request,
    body: EscalateSlaRequest,
    database: _DatabaseDependency,
) -> EscalateSlaResponse:
    escalated_rows = escalate_overdue_cases(
        database,
        raw_role=_role_header(request),
        actor=body.actor,
        reason=body.reason,
        now_override=body.now,
    )
    now_ms = parse_iso_ms(body.now) if body.now is not None else _now_ms()
    effective_now = now_ms if now_ms is not None else _now_ms()
    return EscalateSlaResponse(
        escalated_count=len(escalated_rows),
        cases=[_to_case_response(row, now_ms=effective_now) for row in escalated_rows],
    )


@router.get(
    "/workflow/cases/{case_id}",
    response_model=WorkflowCaseDetailResponse,
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "workflow_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def get_workflow_case(
    request: Request,
    case_id: _CaseId,
    database: _DatabaseDependency,
) -> WorkflowCaseDetailResponse:
    case_row, plans, tasks, audit_rows, overdue = get_case_detail(
        database, raw_role=_role_header(request), case_id=case_id
    )
    case_resp = _to_case_response(case_row, now_ms=_now_ms()).model_copy(
        update={"sla_overdue": overdue}
    )
    return WorkflowCaseDetailResponse(
        case=case_resp,
        plans=[_to_plan_response(row) for row in plans],
        tasks=[_to_task_response(row) for row in tasks],
        audit=[_to_audit_response(row) for row in audit_rows],
    )


@router.post(
    "/workflow/cases/{case_id}/transition",
    response_model=WorkflowCaseResponse,
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "workflow_not_found",
        "workflow_conflict",
        "invalid_workflow_transition",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def transition_workflow_case(
    request: Request,
    case_id: _CaseId,
    body: TransitionCaseRequest,
    database: _DatabaseDependency,
) -> WorkflowCaseResponse:
    row = transition_case(
        database,
        raw_role=_role_header(request),
        case_id=case_id,
        target_status=body.target_status,
        actor=body.actor,
        reason=body.reason,
        expected_status=body.expected_status,
        assignee=body.assignee,
        dismissal_reason_code=body.dismissal_reason_code,
    )
    return _to_case_response(row, now_ms=_now_ms())


@router.post(
    "/workflow/cases/{case_id}/plans/recommend",
    response_model=RecommendPlansResponse,
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "workflow_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def recommend_case_plans(
    request: Request,
    case_id: _CaseId,
    body: RecommendPlansRequest,
    database: _DatabaseDependency,
) -> RecommendPlansResponse:
    weights = CoaWeights(
        coverage_weight=body.weights.coverage_weight,
        speed_weight=body.weights.speed_weight,
        cost_weight=body.weights.cost_weight,
        risk_weight=body.weights.risk_weight,
    )
    plan_rows = recommend_plans_for_case(
        database,
        raw_role=_role_header(request),
        case_id=case_id,
        actor=body.actor,
        weights=weights,
    )
    return RecommendPlansResponse(
        case_id=case_id,
        plans=[_to_plan_response(row) for row in plan_rows],
    )


@router.post(
    "/workflow/plans/{plan_id}/approve",
    response_model=ApprovePlanResponse,
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "workflow_not_found",
        "workflow_conflict",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def approve_action_plan(
    request: Request,
    plan_id: _PlanId,
    body: ApprovePlanRequest,
    database: _DatabaseDependency,
) -> ApprovePlanResponse:
    plan_row, task_row = approve_plan(
        database,
        raw_role=_role_header(request),
        plan_id=plan_id,
        actor=body.actor,
        reason=body.reason,
        assignee=body.assignee,
    )
    return ApprovePlanResponse(
        plan=_to_plan_response(plan_row),
        task=_to_task_response(task_row),
    )


@router.post(
    "/workflow/plans/{plan_id}/reject",
    response_model=ActionPlanResponse,
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "workflow_not_found",
        "workflow_conflict",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def reject_action_plan(
    request: Request,
    plan_id: _PlanId,
    body: RejectPlanRequest,
    database: _DatabaseDependency,
) -> ActionPlanResponse:
    plan_row = reject_plan(
        database,
        raw_role=_role_header(request),
        plan_id=plan_id,
        actor=body.actor,
        reason=body.reason,
    )
    return _to_plan_response(plan_row)


@router.post(
    "/workflow/tasks/{task_id}/execution",
    response_model=WorkflowTaskResponse,
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "workflow_not_found",
        "workflow_conflict",
        "invalid_workflow_transition",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def update_workflow_task_execution(
    request: Request,
    task_id: _TaskId,
    body: UpdateTaskExecutionRequest,
    database: _DatabaseDependency,
) -> WorkflowTaskResponse:
    task_row = update_task_execution(
        database,
        raw_role=_role_header(request),
        task_id=task_id,
        target_status=body.status,
        actor=body.actor,
        result_summary=body.result_summary,
        assignee=body.assignee,
    )
    return _to_task_response(task_row)


@router.get(
    "/workflow/audit",
    response_model=ItemList[WorkflowAuditEntryResponse],
    responses=error_responses(
        "host_not_allowed",
        "permission_denied",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def list_workflow_audit(
    request: Request,
    database: _DatabaseDependency,
    case_id: Annotated[str | None, Query(pattern=r"^cas-[0-9a-f]{16}$")] = None,
    action: AuditAction | None = None,
    limit: _PageLimit = 100,
    offset: _PageOffset = 0,
) -> ItemList[WorkflowAuditEntryResponse]:
    rows, total = list_audit_checked(
        database,
        raw_role=_role_header(request),
        case_id=case_id,
        action=action,
        limit=limit,
        offset=offset,
    )
    return ItemList(items=[_to_audit_response(row) for row in rows], total=total)
