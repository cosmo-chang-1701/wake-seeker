import { useState } from "react";

import {
  ApiError,
  approveWorkflowPlan,
  escalateWorkflowSla,
  fetchWorkflowCaseDetail,
  fetchWorkflowCases,
  fetchWorkflowRbacMatrix,
  recommendWorkflowPlans,
  rejectWorkflowPlan,
  transitionWorkflowCase,
  updateWorkflowTaskExecution,
} from "../api/client";
import type {
  ApprovePlanRequest,
  EscalateSlaRequest,
  ItemList,
  RbacMatrixResponse,
  RbacRole,
  RecommendPlansRequest,
  RejectPlanRequest,
  TransitionCaseRequest,
  UpdateTaskExecutionRequest,
  WorkflowCase,
} from "../api/types";
import { type ApiData, useApiData } from "../api/useApiData";
import { WorkflowWorkbenchSection } from "../components/workflow/WorkflowWorkbenchSection";
import { useOptionalRbacRole } from "../rbacRole";

interface SelectedWorkflowWorkbenchProps {
  actorRole: RbacRole;
  onActorRoleChange: (role: RbacRole) => void;
  rbacMatrix: ApiData<RbacMatrixResponse>;
  cases: ApiData<ItemList<WorkflowCase>>;
  activeCaseId: string;
  onSelectCase: (caseId: string) => void;
  onReloadLists: () => void;
}

/** 僅在已有選取案件時掛載明細查詢，避免發出無效的空路徑請求。 */
function SelectedWorkflowWorkbench({
  actorRole,
  onActorRoleChange,
  rbacMatrix,
  cases,
  activeCaseId,
  onSelectCase,
  onReloadLists,
}: SelectedWorkflowWorkbenchProps) {
  const detail = useApiData(`workflow:case:${activeCaseId}:${actorRole}`, (signal) =>
    fetchWorkflowCaseDetail(activeCaseId, actorRole, signal),
  );

  function reloadAll() {
    onReloadLists();
    detail.reload();
  }

  return (
    <WorkflowWorkbenchSection
      actorRole={actorRole}
      onActorRoleChange={onActorRoleChange}
      rbacMatrix={rbacMatrix}
      cases={cases}
      selectedCaseId={activeCaseId}
      onSelectCase={onSelectCase}
      detail={detail}
      onReload={reloadAll}
      onEscalateSla={async (request: EscalateSlaRequest) => {
        await escalateWorkflowSla(request, actorRole);
        reloadAll();
      }}
      onTransitionCase={async (caseId: string, request: TransitionCaseRequest) => {
        await transitionWorkflowCase(caseId, request, actorRole);
        reloadAll();
      }}
      onRecommendPlans={async (caseId: string, request: RecommendPlansRequest) => {
        await recommendWorkflowPlans(caseId, request, actorRole);
        reloadAll();
      }}
      onApprovePlan={async (planId: string, request: ApprovePlanRequest) => {
        try {
          await approveWorkflowPlan(planId, request, actorRole);
          reloadAll();
        } catch (error) {
          // 權限拒絕也會寫入不可變稽核，立即重整明細讓使用者看到該筆紀錄
          if (error instanceof ApiError && error.code === "permission_denied") {
            detail.reload();
          }
          throw error;
        }
      }}
      onRejectPlan={async (planId: string, request: RejectPlanRequest) => {
        try {
          await rejectWorkflowPlan(planId, request, actorRole);
          reloadAll();
        } catch (error) {
          if (error instanceof ApiError && error.code === "permission_denied") {
            detail.reload();
          }
          throw error;
        }
      }}
      onUpdateTaskExecution={async (taskId: string, request: UpdateTaskExecutionRequest) => {
        await updateWorkflowTaskExecution(taskId, request, actorRole);
        reloadAll();
      }}
    />
  );
}

export function WorkflowPage() {
  const rbacRoleContext = useOptionalRbacRole();
  const [localActorRole, setLocalActorRole] = useState<RbacRole>("operator");
  const actorRole = rbacRoleContext?.actorRole ?? localActorRole;
  const setActorRole = rbacRoleContext?.setActorRole ?? setLocalActorRole;
  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(null);

  const rbacMatrix = useApiData(`workflow:rbac:${actorRole}`, (signal) =>
    fetchWorkflowRbacMatrix(actorRole, signal),
  );
  const cases = useApiData(`workflow:cases:${actorRole}`, (signal) =>
    fetchWorkflowCases({}, actorRole, signal),
  );

  const activeCaseId = selectedCaseId ?? cases.data?.items[0]?.case_id ?? null;

  function reloadLists() {
    cases.reload();
  }

  if (activeCaseId !== null) {
    return (
      <SelectedWorkflowWorkbench
        actorRole={actorRole}
        onActorRoleChange={setActorRole}
        rbacMatrix={rbacMatrix}
        cases={cases}
        activeCaseId={activeCaseId}
        onSelectCase={setSelectedCaseId}
        onReloadLists={reloadLists}
      />
    );
  }

  return (
    <WorkflowWorkbenchSection
      actorRole={actorRole}
      onActorRoleChange={setActorRole}
      rbacMatrix={rbacMatrix}
      cases={cases}
      selectedCaseId={null}
      onSelectCase={setSelectedCaseId}
      detail={null}
      onReload={reloadLists}
      onEscalateSla={async (request) => {
        await escalateWorkflowSla(request, actorRole);
        reloadLists();
      }}
      onTransitionCase={async (caseId, request) => {
        await transitionWorkflowCase(caseId, request, actorRole);
        reloadLists();
      }}
      onRecommendPlans={async (caseId, request) => {
        await recommendWorkflowPlans(caseId, request, actorRole);
        reloadLists();
      }}
      onApprovePlan={async (planId, request) => {
        await approveWorkflowPlan(planId, request, actorRole);
        reloadLists();
      }}
      onRejectPlan={async (planId, request) => {
        await rejectWorkflowPlan(planId, request, actorRole);
        reloadLists();
      }}
      onUpdateTaskExecution={async (taskId, request) => {
        await updateWorkflowTaskExecution(taskId, request, actorRole);
        reloadLists();
      }}
    />
  );
}
