import { useState } from "react";

import { ApiError } from "../../api/client";
import type {
  ActionPlan,
  ApprovalLevel,
  ApprovePlanRequest,
  AuditAction,
  CoaWeightsInput,
  DismissalReasonCode,
  EscalateSlaRequest,
  ItemList,
  PlanStatus,
  RbacMatrixResponse,
  RbacRole,
  RecommendPlansRequest,
  RejectPlanRequest,
  TaskExecutionStatus,
  TransitionCaseRequest,
  UpdateTaskExecutionRequest,
  WorkflowCase,
  WorkflowCaseDetailResponse,
  WorkflowSeverity,
  WorkflowStatus,
  WorkflowTask,
  WorkflowTransitionTarget,
} from "../../api/types";
import type { ApiData } from "../../api/useApiData";
import { formatTime } from "../../labels";
import { SourceStatus } from "../system/SourceStatus";

const WORKFLOW_COLUMNS: readonly WorkflowStatus[] = [
  "new",
  "triaged",
  "assigned",
  "monitoring",
  "resolved",
  "dismissed",
];

const WORKFLOW_STATUS_LABELS: Record<WorkflowStatus, string> = {
  new: "新建立",
  triaged: "已分流",
  assigned: "已指派",
  monitoring: "監控中",
  resolved: "已結案",
  dismissed: "已駁回",
};

const WORKFLOW_STATUS_BADGE_CLASSES: Record<WorkflowStatus, string> = {
  new: "status-badge status-pending",
  triaged: "status-badge status-monitoring",
  assigned: "status-badge status-monitoring",
  monitoring: "status-badge status-monitoring",
  resolved: "status-badge status-confirmed",
  dismissed: "status-badge status-false_positive",
};

// 與後端 state_machine.ALLOWED_WORKFLOW_TRANSITIONS 對齊
const ALLOWED_WORKFLOW_TRANSITIONS: Record<WorkflowStatus, readonly WorkflowTransitionTarget[]> = {
  new: ["triaged", "dismissed"],
  triaged: ["assigned", "monitoring", "dismissed"],
  assigned: ["monitoring", "resolved", "dismissed"],
  monitoring: ["assigned", "resolved", "dismissed"],
  resolved: [],
  dismissed: [],
};

const SEVERITY_LABELS: Record<WorkflowSeverity, string> = {
  high: "高",
  medium: "中",
  low: "低",
};

const SEVERITY_BADGE_CLASSES: Record<WorkflowSeverity, string> = {
  high: "inline-flex items-center rounded-[var(--radius-badge)] border border-danger-border bg-danger-bg px-1.5 py-0.5 text-xs font-bold text-danger-ink",
  medium: "inline-flex items-center rounded-[var(--radius-badge)] border border-warning-border bg-warning-bg px-1.5 py-0.5 text-xs font-bold text-warning-ink",
  low: "inline-flex items-center rounded-[var(--radius-badge)] border border-success-border bg-success-bg px-1.5 py-0.5 text-xs font-bold text-success-ink",
};

const SEVERITY_PIN_COLORS: Record<WorkflowSeverity, string> = {
  high: "#b3261e",
  medium: "#a66a00",
  low: "#0f6b4b",
};

const APPROVAL_LEVEL_LABELS: Record<ApprovalLevel, string> = {
  low: "低風險（操作員可核准）",
  medium: "中風險（需核准員）",
  high: "高風險（需核准員）",
};

const APPROVAL_BADGE_CLASSES: Record<ApprovalLevel, string> = {
  high: "inline-flex items-center rounded-[var(--radius-badge)] border border-danger-border bg-danger-bg px-1.5 py-0.5 text-xs font-bold text-danger-ink",
  medium: "inline-flex items-center rounded-[var(--radius-badge)] border border-warning-border bg-warning-bg px-1.5 py-0.5 text-xs font-bold text-warning-ink",
  low: "inline-flex items-center rounded-[var(--radius-badge)] border border-rule-strong bg-hull-wash px-1.5 py-0.5 text-xs font-semibold text-ink",
};

const PLAN_STATUS_LABELS: Record<PlanStatus, string> = {
  proposed: "待審核",
  approved: "已核准",
  rejected: "已否決",
};

const DISMISSAL_REASONS: readonly { code: DismissalReasonCode; label: string }[] = [
  { code: "false_alarm", label: "誤報（false_alarm）" },
  { code: "known_traffic", label: "已知正常航行（known_traffic）" },
  { code: "sensor_artifact", label: "感測雜訊或誤差（sensor_artifact）" },
  { code: "duplicate_event", label: "重複案件（duplicate_event）" },
  { code: "other", label: "其他（other）" },
];

const DISMISSAL_REASON_LABELS: Record<DismissalReasonCode, string> = {
  false_alarm: "誤報",
  known_traffic: "已知正常航行",
  sensor_artifact: "感測雜訊或誤差",
  duplicate_event: "重複案件",
  other: "其他",
};

const TASK_STATUS_LABELS: Record<TaskExecutionStatus, string> = {
  draft: "草稿",
  approved: "已核准待執行",
  in_progress: "執行中",
  completed: "已完成",
  cancelled: "已取消",
};

const ALLOWED_TASK_EXECUTION_TARGETS: Record<
  TaskExecutionStatus,
  readonly TaskExecutionStatus[]
> = {
  draft: [],
  approved: ["in_progress", "completed", "cancelled"],
  in_progress: ["completed", "cancelled"],
  completed: [],
  cancelled: [],
};

const RBAC_ROLES: readonly RbacRole[] = ["viewer", "operator", "approver", "admin"];

const RBAC_ROLE_LABELS: Record<RbacRole, string> = {
  viewer: "檢視者（viewer）",
  operator: "操作員（operator）",
  approver: "核准員（approver）",
  admin: "管理員（admin）",
};

const AUDIT_ACTION_LABELS: Record<AuditAction, string> = {
  case_created: "建立案件",
  status_transition: "狀態轉移",
  sla_escalated: "SLA 升級",
  plan_proposed: "提出行動方案",
  plan_approved: "核准行動方案",
  plan_rejected: "否決行動方案",
  task_execution_updated: "回填任務執行",
  permission_denied: "權限拒絕（403）",
};

const FACTOR_LABELS: Record<string, string> = {
  coverage_gain: "覆蓋增益",
  time_to_effect_min: "生效速度",
  synthetic_cost: "合成成本",
  risk_score: "作業風險",
};

const DEFAULT_WEIGHTS = {
  coverage_weight: "0.35",
  speed_weight: "0.25",
  cost_weight: "0.20",
  risk_weight: "0.20",
} as const;

const MAP_WIDTH = 520;
const MAP_HEIGHT = 220;
const MAP_PAD_X = 40;
const MAP_PAD_Y = 26;

function formatLatLabel(lat: number): string {
  const absText = Math.abs(lat).toFixed(2);
  const hemisphere = absText === "0.00" || lat >= 0 ? "N" : "S";
  return `${absText}°${hemisphere}`;
}

function formatLonLabel(lon: number): string {
  const absText = Math.abs(lon).toFixed(2);
  const hemisphere = absText === "0.00" || lon >= 0 ? "E" : "W";
  return `${absText}°${hemisphere}`;
}
const MIN_SPAN_DEG = 0.2;

function isRbacRole(value: string): value is RbacRole {
  return RBAC_ROLES.includes(value as RbacRole);
}

function isWorkflowTransitionTarget(value: string): value is WorkflowTransitionTarget {
  return value !== "new" && Object.hasOwn(WORKFLOW_STATUS_LABELS, value);
}

function isDismissalReasonCode(value: string): value is DismissalReasonCode {
  return Object.hasOwn(DISMISSAL_REASON_LABELS, value);
}

function isTaskExecutionStatus(value: string): value is TaskExecutionStatus {
  return Object.hasOwn(TASK_STATUS_LABELS, value);
}

function formatOptionalTime(value: string | null | undefined): string {
  if (value === null || value === undefined || value.trim() === "") {
    return "無";
  }
  return formatTime(value);
}

function formatAgeSeconds(ageS: number | null | undefined): string {
  if (ageS === null || ageS === undefined || !Number.isFinite(ageS)) {
    return "無";
  }
  return `${ageS.toFixed(1)} 秒`;
}

function formatMutationError(error: unknown): string {
  if (error instanceof ApiError) {
    return `操作失敗（HTTP ${error.status} ${error.code}）：${error.message}`;
  }
  if (error instanceof Error) {
    return `操作失敗：${error.message}`;
  }
  return "操作失敗：發生未預期的錯誤。";
}

interface PlottedCase {
  item: WorkflowCase;
  lat: number;
  lon: number;
  x: number;
  y: number;
}

interface MapBounds {
  minLat: number;
  maxLat: number;
  minLon: number;
  maxLon: number;
}

function projectCases(items: WorkflowCase[]): {
  plotted: PlottedCase[];
  unplottedCount: number;
  bounds: MapBounds | null;
} {
  const located: Array<{ item: WorkflowCase; lat: number; lon: number }> = [];
  for (const item of items) {
    if (
      item.lat !== null &&
      item.lon !== null &&
      Number.isFinite(item.lat) &&
      Number.isFinite(item.lon)
    ) {
      located.push({ item, lat: item.lat, lon: item.lon });
    }
  }
  const unplottedCount = items.length - located.length;
  if (located.length === 0) {
    return { plotted: [], unplottedCount, bounds: null };
  }

  let minLat = Math.min(...located.map((entry) => entry.lat));
  let maxLat = Math.max(...located.map((entry) => entry.lat));
  let minLon = Math.min(...located.map((entry) => entry.lon));
  let maxLon = Math.max(...located.map((entry) => entry.lon));

  const latPad = Math.max((maxLat - minLat) * 0.15, MIN_SPAN_DEG / 2);
  const lonPad = Math.max((maxLon - minLon) * 0.15, MIN_SPAN_DEG / 2);
  minLat = Math.max(-90, minLat - latPad);
  maxLat = Math.min(90, maxLat + latPad);
  minLon = Math.max(-180, minLon - lonPad);
  maxLon = Math.min(180, maxLon + lonPad);

  const lonSpan = Math.max(maxLon - minLon, 0.001);
  const latSpan = Math.max(maxLat - minLat, 0.001);
  const plotWidth = MAP_WIDTH - MAP_PAD_X * 2;
  const plotHeight = MAP_HEIGHT - MAP_PAD_Y * 2;

  const plotted = located.map((entry) => ({
    ...entry,
    x: MAP_PAD_X + ((entry.lon - minLon) / lonSpan) * plotWidth,
    y: MAP_PAD_Y + ((maxLat - entry.lat) / latSpan) * plotHeight,
  }));

  return { plotted, unplottedCount, bounds: { minLat, maxLat, minLon, maxLon } };
}

function parseWeightInput(raw: string): number | null {
  const trimmed = raw.trim();
  if (trimmed === "") {
    return null;
  }
  const num = Number(trimmed);
  if (!Number.isFinite(num) || num < 0) {
    return null;
  }
  return num;
}

export interface WorkflowWorkbenchSectionProps {
  actorRole: RbacRole;
  onActorRoleChange: (role: RbacRole) => void;
  rbacMatrix: ApiData<RbacMatrixResponse> | null;
  cases: ApiData<ItemList<WorkflowCase>>;
  selectedCaseId: string | null;
  onSelectCase: (caseId: string) => void;
  detail: ApiData<WorkflowCaseDetailResponse> | null;
  onEscalateSla: (request: EscalateSlaRequest) => Promise<void>;
  onTransitionCase: (caseId: string, request: TransitionCaseRequest) => Promise<void>;
  onRecommendPlans: (caseId: string, request: RecommendPlansRequest) => Promise<void>;
  onApprovePlan: (planId: string, request: ApprovePlanRequest) => Promise<void>;
  onRejectPlan: (planId: string, request: RejectPlanRequest) => Promise<void>;
  onUpdateTaskExecution: (taskId: string, request: UpdateTaskExecutionRequest) => Promise<void>;
}

interface PlanDecisionInput {
  actor: string;
  reason: string;
  assignee: string;
}

interface TaskExecutionInput {
  status: TaskExecutionStatus | "";
  actor: string;
  resultSummary: string;
  assignee: string;
}

export function WorkflowWorkbenchSection({
  actorRole,
  onActorRoleChange,
  rbacMatrix,
  cases,
  selectedCaseId,
  onSelectCase,
  detail,
  onEscalateSla,
  onTransitionCase,
  onRecommendPlans,
  onApprovePlan,
  onRejectPlan,
  onUpdateTaskExecution,
}: WorkflowWorkbenchSectionProps) {
  const [escalateActor, setEscalateActor] = useState("");
  const [escalateReason, setEscalateReason] = useState("高嚴重度案件超過 SLA 時限，執行升級通知");

  const [transitionTarget, setTransitionTarget] = useState<WorkflowTransitionTarget | "">("");
  const [transitionActor, setTransitionActor] = useState("");
  const [transitionReason, setTransitionReason] = useState("");
  const [transitionAssignee, setTransitionAssignee] = useState("");
  const [dismissalCode, setDismissalCode] = useState<DismissalReasonCode | "">("");

  const [recommendActor, setRecommendActor] = useState("");
  const [coverageWeight, setCoverageWeight] = useState<string>(DEFAULT_WEIGHTS.coverage_weight);
  const [speedWeight, setSpeedWeight] = useState<string>(DEFAULT_WEIGHTS.speed_weight);
  const [costWeight, setCostWeight] = useState<string>(DEFAULT_WEIGHTS.cost_weight);
  const [riskWeight, setRiskWeight] = useState<string>(DEFAULT_WEIGHTS.risk_weight);

  const [planInputs, setPlanInputs] = useState<Record<string, PlanDecisionInput>>({});
  const [taskInputs, setTaskInputs] = useState<Record<string, TaskExecutionInput>>({});

  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);

  const caseItems = cases.data?.items ?? [];
  const selectedDetail = detail?.data ?? null;
  const activeCase = selectedDetail?.case ?? null;
  const plans: ActionPlan[] = selectedDetail?.plans ?? [];
  const tasks: WorkflowTask[] = selectedDetail?.tasks ?? [];
  const auditEntries = selectedDetail?.audit ?? [];

  const activeRolePermissions =
    rbacMatrix?.data?.roles.find((entry) => entry.role === actorRole)?.permissions ?? [];

  const allowedTargets = activeCase ? ALLOWED_WORKFLOW_TRANSITIONS[activeCase.status] : [];
  const effectiveTarget: WorkflowTransitionTarget | "" =
    transitionTarget !== "" && allowedTargets.includes(transitionTarget)
      ? transitionTarget
      : (allowedTargets[0] ?? "");

  const { plotted, unplottedCount, bounds } = projectCases(caseItems);
  const overdueCount = caseItems.filter((item) => item.sla_overdue).length;
  const escalatedCount = caseItems.filter((item) => item.escalated).length;

  function clearFeedback() {
    setActionError(null);
    setActionSuccess(null);
  }

  function handleSelectCase(caseId: string) {
    if (caseId !== selectedCaseId) {
      setTransitionTarget("");
      setDismissalCode("");
      clearFeedback();
    }
    onSelectCase(caseId);
  }

  function getPlanInput(planId: string): PlanDecisionInput {
    return planInputs[planId] ?? { actor: "", reason: "", assignee: "" };
  }

  function updatePlanInput(planId: string, patch: Partial<PlanDecisionInput>) {
    setPlanInputs((prev) => {
      const current = prev[planId] ?? { actor: "", reason: "", assignee: "" };
      return { ...prev, [planId]: { ...current, ...patch } };
    });
  }

  function getTaskInput(task: WorkflowTask): TaskExecutionInput {
    const existing = taskInputs[task.task_id];
    if (existing) {
      return existing;
    }
    const allowed = ALLOWED_TASK_EXECUTION_TARGETS[task.status];
    return {
      status: allowed[0] ?? "",
      actor: "",
      resultSummary: "",
      assignee: task.assignee ?? "",
    };
  }

  function updateTaskInput(task: WorkflowTask, patch: Partial<TaskExecutionInput>) {
    setTaskInputs((prev) => {
      const allowed = ALLOWED_TASK_EXECUTION_TARGETS[task.status];
      const current = prev[task.task_id] ?? {
        status: allowed[0] ?? "",
        actor: "",
        resultSummary: "",
        assignee: task.assignee ?? "",
      };
      return { ...prev, [task.task_id]: { ...current, ...patch } };
    });
  }

  async function runAction(action: () => Promise<void>, successMessage: string): Promise<boolean> {
    setBusy(true);
    clearFeedback();
    try {
      await action();
      setActionSuccess(successMessage);
      return true;
    } catch (error) {
      setActionError(formatMutationError(error));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function handleEscalateSlaSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const actor = escalateActor.trim();
    const reason = escalateReason.trim();
    if (actor === "" || reason === "") {
      setActionError("執行 SLA 升級必須填入操作者與原因。");
      return;
    }
    await runAction(
      () => onEscalateSla({ actor, reason }),
      "已完成逾時案件 SLA 升級檢查。",
    );
  }

  async function handleTransitionSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeCase || effectiveTarget === "") {
      return;
    }
    const actor = transitionActor.trim();
    const reason = transitionReason.trim();
    if (actor === "" || reason === "") {
      setActionError("狀態轉移必須填入操作者與原因。");
      return;
    }
    if (effectiveTarget === "dismissed" && dismissalCode === "") {
      setActionError("轉移至已駁回（dismissed）狀態必須選擇駁回原因碼。");
      return;
    }
    const payload: TransitionCaseRequest = {
      target_status: effectiveTarget,
      actor,
      reason,
      expected_status: activeCase.status,
      ...(transitionAssignee.trim() !== "" ? { assignee: transitionAssignee.trim() } : {}),
      ...(effectiveTarget === "dismissed" && dismissalCode !== ""
        ? { dismissal_reason_code: dismissalCode }
        : {}),
    };
    const ok = await runAction(
      () => onTransitionCase(activeCase.case_id, payload),
      `已將案件 ${activeCase.case_id} 轉移至「${WORKFLOW_STATUS_LABELS[effectiveTarget]}」。`,
    );
    if (ok) {
      setTransitionReason("");
      setDismissalCode("");
    }
  }

  async function handleRecommendSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeCase) {
      return;
    }
    const actor = recommendActor.trim();
    if (actor === "") {
      setActionError("產生行動方案建議必須填入操作者。");
      return;
    }
    const parsedCoverage = parseWeightInput(coverageWeight);
    const parsedSpeed = parseWeightInput(speedWeight);
    const parsedCost = parseWeightInput(costWeight);
    const parsedRisk = parseWeightInput(riskWeight);
    if (
      parsedCoverage === null ||
      parsedSpeed === null ||
      parsedCost === null ||
      parsedRisk === null
    ) {
      setActionError("COA 權重必須為非負數值。");
      return;
    }
    if (parsedCoverage + parsedSpeed + parsedCost + parsedRisk <= 0) {
      setActionError("COA 權重總和必須大於 0。");
      return;
    }
    const weights: CoaWeightsInput = {
      coverage_weight: parsedCoverage,
      speed_weight: parsedSpeed,
      cost_weight: parsedCost,
      risk_weight: parsedRisk,
    };
    await runAction(
      () => onRecommendPlans(activeCase.case_id, { actor, weights }),
      `已依調整權重為案件 ${activeCase.case_id} 產生民用行動方案建議。`,
    );
  }

  async function handlePlanDecision(plan: ActionPlan, decision: "approve" | "reject") {
    const input = getPlanInput(plan.plan_id);
    const actor = input.actor.trim();
    const reason = input.reason.trim();
    if (actor === "" || reason === "") {
      setActionError("核准或否決行動方案必須填入操作者與原因。");
      return;
    }
    if (decision === "approve") {
      const payload: ApprovePlanRequest = {
        actor,
        reason,
        ...(input.assignee.trim() !== "" ? { assignee: input.assignee.trim() } : {}),
      };
      await runAction(
        () => onApprovePlan(plan.plan_id, payload),
        `已核准方案「${plan.label}」並建立對應任務。`,
      );
      return;
    }
    await runAction(
      () => onRejectPlan(plan.plan_id, { actor, reason }),
      `已否決方案「${plan.label}」。`,
    );
  }

  async function handleTaskExecutionSubmit(
    event: React.FormEvent<HTMLFormElement>,
    task: WorkflowTask,
  ) {
    event.preventDefault();
    const input = getTaskInput(task);
    const actor = input.actor.trim();
    const resultSummary = input.resultSummary.trim();
    if (input.status === "") {
      return;
    }
    if (actor === "" || resultSummary === "") {
      setActionError("回填任務執行結果必須填入操作者與結果摘要。");
      return;
    }
    const payload: UpdateTaskExecutionRequest = {
      status: input.status,
      actor,
      result_summary: resultSummary,
      ...(input.assignee.trim() !== "" ? { assignee: input.assignee.trim() } : {}),
    };
    const ok = await runAction(
      () => onUpdateTaskExecution(task.task_id, payload),
      `已更新任務 ${task.task_id} 執行狀態為「${TASK_STATUS_LABELS[input.status]}」。`,
    );
    if (ok) {
      updateTaskInput(task, { resultSummary: "" });
    }
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4 border-b border-rule pb-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="m-0 text-2xl font-bold tracking-[-0.02em] text-ink">
              決策工作流與民用行動方案
            </h2>
            <strong className="inline-flex items-center rounded-[var(--radius-badge)] border border-synthetic-border bg-synthetic-bg px-2 py-0.5 text-xs font-bold text-synthetic-ink">
              合成成本與示範工作流
            </strong>
          </div>
          <p className="m-0 text-sm text-ink-muted">
            三視圖（看板／空間座標分布／案件明細與稽核時間軸）同步連動；權限檢查一律由後端強制執行，前端不隱藏受限按鈕。
          </p>
        </div>

        <div className="flex flex-wrap items-end gap-3 rounded-[var(--radius-frame)] border border-rule bg-hull p-3">
          <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
            <span>工作流角色（RBAC 測試）</span>
            <select
              aria-label="工作流角色（RBAC 測試）"
              className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2.5 py-1.5 text-sm font-medium text-ink"
              value={actorRole}
              onChange={(event) => {
                if (isRbacRole(event.target.value)) {
                  clearFeedback();
                  onActorRoleChange(event.target.value);
                }
              }}
            >
              {RBAC_ROLES.map((role) => (
                <option key={role} value={role}>
                  {RBAC_ROLE_LABELS[role]}
                </option>
              ))}
            </select>
          </label>
          <div className="flex flex-col gap-1 text-xs text-ink-muted">
            <span>目前角色權限數：{activeRolePermissions.length}</span>
            <span className="font-mono text-[0.7rem] text-ink">
              X-Actor-Role: {actorRole}
            </span>
          </div>
        </div>
      </header>

      {actionError !== null && (
        <div
          role="alert"
          className="rounded-[var(--radius-frame)] border border-danger-border bg-danger-bg px-4 py-3 text-sm font-medium text-danger-ink"
        >
          {actionError}
        </div>
      )}
      {actionSuccess !== null && (
        <output className="block rounded-[var(--radius-frame)] border border-success-border bg-success-bg px-4 py-3 text-sm font-medium text-success-ink">
          {actionSuccess}
        </output>
      )}

      {/* 頂部 KPI 與 SLA 升級工具列 */}
      <section className="flex flex-wrap items-center justify-between gap-4 rounded-[var(--radius-frame)] border border-rule bg-hull p-4">
        <div className="flex flex-wrap items-center gap-6 text-sm">
          <div>
            <span className="text-ink-muted">案件總數</span>
            <strong className="ml-2 font-mono text-base text-ink">{caseItems.length}</strong>
          </div>
          <div>
            <span className="text-ink-muted">SLA 逾期</span>
            <strong className="ml-2 font-mono text-base text-danger-ink">{overdueCount}</strong>
          </div>
          <div>
            <span className="text-ink-muted">已升級</span>
            <strong className="ml-2 font-mono text-base text-warning-ink">{escalatedCount}</strong>
          </div>
        </div>

        <form onSubmit={handleEscalateSlaSubmit} className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            <span>升級操作者</span>
            <input
              type="text"
              aria-label="升級操作者"
              placeholder="例如 duty.lead"
              className="w-36 rounded-[var(--radius-control)] border border-rule-strong bg-white px-2.5 py-1 text-sm text-ink"
              value={escalateActor}
              onChange={(event) => setEscalateActor(event.target.value)}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            <span>升級原因</span>
            <input
              type="text"
              aria-label="升級原因"
              className="w-60 rounded-[var(--radius-control)] border border-rule-strong bg-white px-2.5 py-1 text-sm text-ink"
              value={escalateReason}
              onChange={(event) => setEscalateReason(event.target.value)}
            />
          </label>
          <button
            type="submit"
            disabled={busy}
            className="cursor-pointer rounded-[var(--radius-control)] border border-warning-border bg-warning-bg px-3 py-1.5 text-sm font-semibold text-warning-ink transition-colors hover:bg-[#f9e9c4] disabled:cursor-not-allowed disabled:opacity-50"
          >
            執行 SLA 升級檢查
          </button>
        </form>
      </section>

      <SourceStatus label="工作流案件清單" source={cases} />

      {/* 視圖 1：六欄看板 */}
      <section aria-labelledby="workflow-kanban-heading" className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 id="workflow-kanban-heading" className="m-0 text-base font-bold text-ink">
            案件看板（6 狀態）
          </h3>
          <span className="text-xs text-ink-muted">點擊案件卡片可同步切換地圖標記與明細檢視</span>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-6">
          {WORKFLOW_COLUMNS.map((columnStatus) => {
            const columnCases = caseItems.filter((item) => item.status === columnStatus);
            return (
              <div
                key={columnStatus}
                data-kanban-column={columnStatus}
                className="flex min-h-[160px] flex-col rounded-[var(--radius-frame)] border border-rule bg-hull-wash"
              >
                <div className="flex items-center justify-between border-b border-rule px-3 py-2">
                  <span className="text-xs font-bold text-ink">
                    {WORKFLOW_STATUS_LABELS[columnStatus]}
                    <span className="ml-1 font-mono font-normal text-ink-muted">
                      ({columnStatus})
                    </span>
                  </span>
                  <span className="rounded-[var(--radius-badge)] bg-white px-1.5 py-0.5 font-mono text-xs font-semibold text-ink">
                    {columnCases.length}
                  </span>
                </div>

                <div className="flex flex-1 flex-col gap-2 p-2">
                  {columnCases.length === 0 ? (
                    <p className="m-0 py-4 text-center text-xs text-ink-muted">無案件</p>
                  ) : (
                    columnCases.map((item) => {
                      const isSelected = item.case_id === selectedCaseId;
                      const isUrgent = item.sla_overdue || item.escalated;
                      return (
                        <button
                          key={item.case_id}
                          type="button"
                          aria-pressed={isSelected}
                          onClick={() => handleSelectCase(item.case_id)}
                          className={[
                            "cursor-pointer rounded-[var(--radius-control)] border p-2.5 text-left transition-colors",
                            isSelected
                              ? "border-channel bg-channel-soft ring-2 ring-channel/30"
                              : isUrgent
                                ? "border-danger-border bg-danger-bg/40 hover:bg-danger-bg/70"
                                : "border-rule bg-hull hover:bg-hull-hover",
                          ].join(" ")}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-1">
                            <span className="font-mono text-[0.7rem] text-ink-muted">
                              {item.case_id}
                            </span>
                            <span className={SEVERITY_BADGE_CLASSES[item.severity]}>
                              {SEVERITY_LABELS[item.severity]}
                            </span>
                          </div>
                          <p className="m-0 mt-1 text-sm font-semibold leading-snug text-ink">
                            {item.title}
                          </p>
                          <div className="mt-1.5 flex flex-wrap gap-1">
                            {item.sla_overdue && (
                              <span className="inline-flex items-center rounded-[var(--radius-badge)] border border-danger-border bg-danger-bg px-1.5 py-0.5 text-[0.7rem] font-bold text-danger-ink">
                                SLA 逾期
                              </span>
                            )}
                            {item.escalated && (
                              <span className="inline-flex items-center rounded-[var(--radius-badge)] border border-warning-border bg-warning-bg px-1.5 py-0.5 text-[0.7rem] font-bold text-warning-ink">
                                已升級
                              </span>
                            )}
                          </div>
                          <p className="m-0 mt-1.5 text-xs text-ink-muted">
                            來源：{item.source}
                            {item.assignee ? ` · 負責人：${item.assignee}` : ""}
                          </p>
                        </button>
                      );
                    })
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* 視圖 2：輕量 SVG 空間位置分布 */}
      <section
        aria-labelledby="workflow-map-heading"
        className="rounded-[var(--radius-frame)] border border-rule bg-hull p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 pb-3">
          <div>
            <h3 id="workflow-map-heading" className="m-0 text-base font-bold text-ink">
              案件空間位置分布（SVG 座標摘要）
            </h3>
            <p className="m-0 text-xs text-ink-muted">
              僅繪製具備有效經緯度（lat / lon）的案件，點擊圖上標記可同步選取案件。
              {unplottedCount > 0 ? ` 另有 ${unplottedCount} 筆無座標案件未繪製。` : ""}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs text-ink-muted">
            <span className="inline-flex items-center gap-1">
              <span className="inline-block h-2.5 w-2.5 rounded-full bg-[#b3261e]" aria-hidden="true" />
              高嚴重度
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="inline-block h-2.5 w-2.5 rounded-full bg-[#a66a00]" aria-hidden="true" />
              中嚴重度
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="inline-block h-2.5 w-2.5 rounded-full bg-[#0f6b4b]" aria-hidden="true" />
              低嚴重度
            </span>
          </div>
        </div>

        {plotted.length === 0 || bounds === null ? (
          <p className="m-0 rounded-[var(--radius-control)] border border-dashed border-rule-strong bg-hull-wash px-4 py-6 text-center text-sm text-ink-muted">
            目前沒有具備座標資訊的工作流案件可供繪製。
          </p>
        ) : (
          <div className="relative w-full max-w-[760px]">
            <svg
              viewBox={`0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`}
              role="img"
              aria-label="工作流案件空間位置分布圖"
              className="block h-auto w-full rounded-[var(--radius-control)] border border-rule bg-[#f7fafc]"
            >
              {/* 背景經緯網格線 */}
              {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
                const gx = MAP_PAD_X + frac * (MAP_WIDTH - MAP_PAD_X * 2);
                const gy = MAP_PAD_Y + frac * (MAP_HEIGHT - MAP_PAD_Y * 2);
                return (
                  <g key={frac}>
                    <line
                      x1={gx}
                      y1={MAP_PAD_Y}
                      x2={gx}
                      y2={MAP_HEIGHT - MAP_PAD_Y}
                      stroke="#dce6ed"
                      strokeWidth="1"
                    />
                    <line
                      x1={MAP_PAD_X}
                      y1={gy}
                      x2={MAP_WIDTH - MAP_PAD_X}
                      y2={gy}
                      stroke="#dce6ed"
                      strokeWidth="1"
                    />
                  </g>
                );
              })}
              <rect
                x={MAP_PAD_X}
                y={MAP_PAD_Y}
                width={MAP_WIDTH - MAP_PAD_X * 2}
                height={MAP_HEIGHT - MAP_PAD_Y * 2}
                fill="none"
                stroke="#9db0bd"
                strokeWidth="1"
              />
              <text x={MAP_PAD_X} y={16} fontSize="10" fill="#4c6070">
                {formatLatLabel(bounds.maxLat)}
              </text>
              <text x={MAP_PAD_X} y={MAP_HEIGHT - 8} fontSize="10" fill="#4c6070">
                {formatLatLabel(bounds.minLat)}
              </text>
              <text x={MAP_PAD_X + 64} y={MAP_HEIGHT - 8} fontSize="10" fill="#4c6070">
                {formatLonLabel(bounds.minLon)}
              </text>
              <text
                x={MAP_WIDTH - MAP_PAD_X}
                y={MAP_HEIGHT - 8}
                textAnchor="end"
                fontSize="10"
                fill="#4c6070"
              >
                {formatLonLabel(bounds.maxLon)}
              </text>

              {plotted.map(({ item, lat, lon, x, y }) => {
                const isSelected = item.case_id === selectedCaseId;
                const isUrgent = item.sla_overdue || item.escalated;
                return (
                  <g key={item.case_id} aria-hidden="true">
                    {isUrgent && (
                      <circle
                        cx={x}
                        cy={y}
                        r={isSelected ? 14 : 11}
                        fill="none"
                        stroke="#b3261e"
                        strokeWidth="1.75"
                        strokeDasharray="3 2"
                      />
                    )}
                    {isSelected && (
                      <circle
                        cx={x}
                        cy={y}
                        r={10}
                        fill="#0c5e8c"
                        fillOpacity="0.2"
                        stroke="#0c5e8c"
                        strokeWidth="2"
                      />
                    )}
                    <circle
                      cx={x}
                      cy={y}
                      r={isSelected ? 6.5 : 5}
                      fill={SEVERITY_PIN_COLORS[item.severity]}
                      stroke="#ffffff"
                      strokeWidth="1.5"
                    />
                    <title>
                      {`${item.case_id} ${item.title} (${lat.toFixed(3)}, ${lon.toFixed(3)})`}
                    </title>
                  </g>
                );
              })}
            </svg>
            {plotted.map(({ item, lat, lon, x, y }) => {
              const isSelected = item.case_id === selectedCaseId;
              return (
                <button
                  key={item.case_id}
                  type="button"
                  data-map-pin={item.case_id}
                  aria-label={`選取案件 ${item.case_id}：${item.title}（${lat.toFixed(3)}, ${lon.toFixed(3)}）`}
                  aria-pressed={isSelected}
                  onClick={() => handleSelectCase(item.case_id)}
                  style={{
                    left: `${(x / MAP_WIDTH) * 100}%`,
                    top: `${(y / MAP_HEIGHT) * 100}%`,
                  }}
                  className="absolute h-6 w-6 -translate-x-1/2 -translate-y-1/2 cursor-pointer rounded-full border-0 bg-transparent p-0 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0c5e8c]"
                  title={`${item.case_id} ${item.title} (${lat.toFixed(3)}, ${lon.toFixed(3)})`}
                />
              );
            })}
          </div>
        )}
      </section>

      {/* 視圖 3：案件明細、行動方案、任務回填與稽核時間軸 */}
      <section aria-labelledby="workflow-detail-heading" className="space-y-4">
        <h3 id="workflow-detail-heading" className="m-0 text-base font-bold text-ink">
          案件明細、行動方案與不可變稽核
        </h3>

        {detail !== null && <SourceStatus label="案件明細" source={detail} />}

        {activeCase === null ? (
          <div className="rounded-[var(--radius-frame)] border border-rule bg-hull p-6 text-sm text-ink-muted">
            請自上方看板或地圖標記選取一筆工作流案件。
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            {/* 左半欄：基本資訊與狀態轉移 */}
            <div className="space-y-4 xl:col-span-5">
              <div className="rounded-[var(--radius-frame)] border border-rule bg-hull p-4 space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <p className="m-0 font-mono text-xs text-ink-muted">{activeCase.case_id}</p>
                    <h4 className="m-0 mt-0.5 text-lg font-bold text-ink">{activeCase.title}</h4>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className={WORKFLOW_STATUS_BADGE_CLASSES[activeCase.status]}>
                      {WORKFLOW_STATUS_LABELS[activeCase.status]}
                    </span>
                    <span className={SEVERITY_BADGE_CLASSES[activeCase.severity]}>
                      {SEVERITY_LABELS[activeCase.severity]}
                    </span>
                    {activeCase.sla_overdue && (
                      <span className="inline-flex items-center rounded-[var(--radius-badge)] border border-danger-border bg-danger-bg px-1.5 py-0.5 text-xs font-bold text-danger-ink">
                        SLA 逾期
                      </span>
                    )}
                    {activeCase.escalated && (
                      <span className="inline-flex items-center rounded-[var(--radius-badge)] border border-warning-border bg-warning-bg px-1.5 py-0.5 text-xs font-bold text-warning-ink">
                        已升級
                      </span>
                    )}
                  </div>
                </div>

                <dl className="m-0 grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
                  <div>
                    <dt className="text-ink-muted">資料來源</dt>
                    <dd className="m-0 font-mono text-ink">{activeCase.source}</dd>
                  </div>
                  <div>
                    <dt className="text-ink-muted">感測站</dt>
                    <dd className="m-0 font-mono text-ink">{activeCase.station ?? "無"}</dd>
                  </div>
                  <div>
                    <dt className="text-ink-muted">定位時間（UTC）</dt>
                    <dd className="m-0 font-mono text-ink">
                      {formatOptionalTime(activeCase.position_at)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-ink-muted">資料年齡</dt>
                    <dd className="m-0 font-mono text-ink">{formatAgeSeconds(activeCase.age_s)}</dd>
                  </div>
                  <div>
                    <dt className="text-ink-muted">座標（lat, lon）</dt>
                    <dd className="m-0 font-mono text-ink">
                      {activeCase.lat !== null && activeCase.lon !== null
                        ? `${activeCase.lat.toFixed(4)}, ${activeCase.lon.toFixed(4)}`
                        : "無座標"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-ink-muted">負責人</dt>
                    <dd className="m-0 text-ink">{activeCase.assignee ?? "未指派"}</dd>
                  </div>
                  <div>
                    <dt className="text-ink-muted">SLA 期限（UTC）</dt>
                    <dd className="m-0 font-mono text-ink">{formatTime(activeCase.sla_due_at)}</dd>
                  </div>
                  <div>
                    <dt className="text-ink-muted">升級時間（UTC）</dt>
                    <dd className="m-0 font-mono text-ink">
                      {formatOptionalTime(activeCase.escalated_at)}
                    </dd>
                  </div>
                  {activeCase.dismissal_reason_code !== null && (
                    <div className="col-span-2">
                      <dt className="text-ink-muted">駁回原因碼</dt>
                      <dd className="m-0 font-semibold text-ink">
                        {DISMISSAL_REASON_LABELS[activeCase.dismissal_reason_code]}（
                        {activeCase.dismissal_reason_code}）
                      </dd>
                    </div>
                  )}
                </dl>
              </div>

              {/* 狀態轉移表單 */}
              <form
                onSubmit={handleTransitionSubmit}
                className="space-y-3 rounded-[var(--radius-frame)] border border-rule bg-hull p-4"
              >
                <h4 className="m-0 text-sm font-bold text-ink">工作流狀態轉移</h4>
                {allowedTargets.length === 0 ? (
                  <p className="m-0 text-xs text-ink-muted">
                    此案件已處於終態（{WORKFLOW_STATUS_LABELS[activeCase.status]}），無法再轉移狀態。
                  </p>
                ) : (
                  <>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      <label className="flex flex-col gap-1 text-xs text-ink-muted">
                        <span>目標狀態</span>
                        <select
                          aria-label="目標狀態"
                          className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2.5 py-1.5 text-sm text-ink"
                          value={effectiveTarget}
                          onChange={(event) => {
                            if (isWorkflowTransitionTarget(event.target.value)) {
                              setTransitionTarget(event.target.value);
                            }
                          }}
                        >
                          {allowedTargets.map((target) => (
                            <option key={target} value={target}>
                              {WORKFLOW_STATUS_LABELS[target]}（{target}）
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="flex flex-col gap-1 text-xs text-ink-muted">
                        <span>指派對象（選填）</span>
                        <input
                          type="text"
                          aria-label="指派對象"
                          placeholder="例如 harbor.ops"
                          className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2.5 py-1.5 text-sm text-ink"
                          value={transitionAssignee}
                          onChange={(event) => setTransitionAssignee(event.target.value)}
                        />
                      </label>
                    </div>

                    {effectiveTarget === "dismissed" && (
                      <label className="flex flex-col gap-1 text-xs text-ink-muted">
                        <span>駁回原因碼（必填）</span>
                        <select
                          aria-label="駁回原因碼"
                          className="rounded-[var(--radius-control)] border border-danger-border bg-white px-2.5 py-1.5 text-sm text-ink"
                          value={dismissalCode}
                          onChange={(event) => {
                            const value = event.target.value;
                            setDismissalCode(isDismissalReasonCode(value) ? value : "");
                          }}
                        >
                          <option value="">請選擇駁回原因碼</option>
                          {DISMISSAL_REASONS.map((entry) => (
                            <option key={entry.code} value={entry.code}>
                              {entry.label}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}

                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      <label className="flex flex-col gap-1 text-xs text-ink-muted">
                        <span>轉移操作者</span>
                        <input
                          type="text"
                          aria-label="轉移操作者"
                          placeholder="例如 operator.a"
                          className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2.5 py-1.5 text-sm text-ink"
                          value={transitionActor}
                          onChange={(event) => setTransitionActor(event.target.value)}
                        />
                      </label>
                      <label className="flex flex-col gap-1 text-xs text-ink-muted">
                        <span>轉移原因</span>
                        <input
                          type="text"
                          aria-label="轉移原因"
                          placeholder="請說明判斷依據"
                          className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2.5 py-1.5 text-sm text-ink"
                          value={transitionReason}
                          onChange={(event) => setTransitionReason(event.target.value)}
                        />
                      </label>
                    </div>

                    <button
                      type="submit"
                      disabled={busy}
                      className="cursor-pointer rounded-[var(--radius-control)] bg-channel px-3 py-1.5 text-sm font-semibold text-white transition-colors hover:bg-channel-hover disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      執行狀態轉移
                    </button>
                  </>
                )}
              </form>

              {/* 任務執行結果回填 */}
              <div className="space-y-3 rounded-[var(--radius-frame)] border border-rule bg-hull p-4">
                <h4 className="m-0 text-sm font-bold text-ink">已核准任務與執行回填</h4>
                {tasks.length === 0 ? (
                  <p className="m-0 text-xs text-ink-muted">尚無已核准建立的任務。</p>
                ) : (
                  <div className="space-y-3">
                    {tasks.map((task) => {
                      const input = getTaskInput(task);
                      const allowedTaskTargets = ALLOWED_TASK_EXECUTION_TARGETS[task.status];
                      return (
                        <div
                          key={task.task_id}
                          className="space-y-2 rounded-[var(--radius-control)] border border-rule bg-hull-wash p-3"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-mono text-xs font-bold text-ink">
                              {task.task_id}
                            </span>
                            <span className="status-badge status-monitoring">
                              {TASK_STATUS_LABELS[task.status]}
                            </span>
                          </div>
                          <p className="m-0 text-xs text-ink-muted">
                            負責人：{task.assignee ?? "未指派"} · 更新時間：
                            {formatTime(task.updated_at)}
                          </p>
                          <p className="m-0 text-xs text-ink">{task.reason}</p>

                          {allowedTaskTargets.length > 0 && (
                            <form
                              onSubmit={(event) => handleTaskExecutionSubmit(event, task)}
                              className="space-y-2 border-t border-rule pt-2"
                            >
                              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                                <label className="flex flex-col gap-1 text-xs text-ink-muted">
                                  <span>執行狀態（{task.task_id}）</span>
                                  <select
                                    aria-label={`執行狀態 ${task.task_id}`}
                                    className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2 py-1 text-xs text-ink"
                                    value={input.status}
                                    onChange={(event) => {
                                      if (isTaskExecutionStatus(event.target.value)) {
                                        updateTaskInput(task, { status: event.target.value });
                                      }
                                    }}
                                  >
                                    {allowedTaskTargets.map((status) => (
                                      <option key={status} value={status}>
                                        {TASK_STATUS_LABELS[status]}（{status}）
                                      </option>
                                    ))}
                                  </select>
                                </label>
                                <label className="flex flex-col gap-1 text-xs text-ink-muted">
                                  <span>回填操作者</span>
                                  <input
                                    type="text"
                                    aria-label={`回填操作者 ${task.task_id}`}
                                    placeholder="例如 operator.a"
                                    className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2 py-1 text-xs text-ink"
                                    value={input.actor}
                                    onChange={(event) =>
                                      updateTaskInput(task, { actor: event.target.value })
                                    }
                                  />
                                </label>
                              </div>
                              <label className="flex flex-col gap-1 text-xs text-ink-muted">
                                <span>執行結果摘要</span>
                                <input
                                  type="text"
                                  aria-label={`執行結果摘要 ${task.task_id}`}
                                  placeholder="填寫現場或岸端查核結果"
                                  className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2 py-1 text-xs text-ink"
                                  value={input.resultSummary}
                                  onChange={(event) =>
                                    updateTaskInput(task, { resultSummary: event.target.value })
                                  }
                                />
                              </label>
                              <button
                                type="submit"
                                disabled={busy}
                                className="cursor-pointer rounded-[var(--radius-control)] bg-channel px-2.5 py-1 text-xs font-semibold text-white transition-colors hover:bg-channel-hover disabled:cursor-not-allowed disabled:opacity-50"
                              >
                                回填執行結果
                              </button>
                            </form>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>

            {/* 右半欄：COA 權重、行動方案列表與不可變稽核時間軸 */}
            <div className="space-y-4 xl:col-span-7">
              <form
                onSubmit={handleRecommendSubmit}
                className="space-y-3 rounded-[var(--radius-frame)] border border-rule bg-hull p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h4 className="m-0 text-sm font-bold text-ink">
                    民用行動方案（COA）權重調整與建議
                  </h4>
                  <span className="text-xs text-ink-muted">後端會自動正規化權重總和為 1.0</span>
                </div>

                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <label className="flex flex-col gap-1 text-xs text-ink-muted">
                    <span>覆蓋增益權重</span>
                    <input
                      type="number"
                      min="0"
                      step="0.05"
                      aria-label="覆蓋增益權重"
                      className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2 py-1 text-sm font-mono text-ink"
                      value={coverageWeight}
                      onChange={(event) => setCoverageWeight(event.target.value)}
                    />
                  </label>
                  <label className="flex flex-col gap-1 text-xs text-ink-muted">
                    <span>生效速度權重</span>
                    <input
                      type="number"
                      min="0"
                      step="0.05"
                      aria-label="生效速度權重"
                      className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2 py-1 text-sm font-mono text-ink"
                      value={speedWeight}
                      onChange={(event) => setSpeedWeight(event.target.value)}
                    />
                  </label>
                  <label className="flex flex-col gap-1 text-xs text-ink-muted">
                    <span>合成成本權重</span>
                    <input
                      type="number"
                      min="0"
                      step="0.05"
                      aria-label="合成成本權重"
                      className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2 py-1 text-sm font-mono text-ink"
                      value={costWeight}
                      onChange={(event) => setCostWeight(event.target.value)}
                    />
                  </label>
                  <label className="flex flex-col gap-1 text-xs text-ink-muted">
                    <span>作業風險權重</span>
                    <input
                      type="number"
                      min="0"
                      step="0.05"
                      aria-label="作業風險權重"
                      className="rounded-[var(--radius-control)] border border-rule-strong bg-white px-2 py-1 text-sm font-mono text-ink"
                      value={riskWeight}
                      onChange={(event) => setRiskWeight(event.target.value)}
                    />
                  </label>
                </div>

                <div className="flex flex-wrap items-end gap-2">
                  <label className="flex flex-col gap-1 text-xs text-ink-muted">
                    <span>建議操作者</span>
                    <input
                      type="text"
                      aria-label="建議操作者"
                      placeholder="例如 operator.a"
                      className="w-44 rounded-[var(--radius-control)] border border-rule-strong bg-white px-2.5 py-1.5 text-sm text-ink"
                      value={recommendActor}
                      onChange={(event) => setRecommendActor(event.target.value)}
                    />
                  </label>
                  <button
                    type="submit"
                    disabled={busy}
                    className="cursor-pointer rounded-[var(--radius-control)] bg-channel px-3 py-1.5 text-sm font-semibold text-white transition-colors hover:bg-channel-hover disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    產生行動方案建議
                  </button>
                </div>
              </form>

              <div className="space-y-3 rounded-[var(--radius-frame)] border border-rule bg-hull p-4">
                <div className="flex items-center justify-between">
                  <h4 className="m-0 text-sm font-bold text-ink">
                    候選民用行動方案（{plans.length}）
                  </h4>
                  <span className="text-xs text-ink-muted">
                    操作員嘗試核准中高風險方案時，後端將回傳 403 permission_denied
                  </span>
                </div>

                {plans.length === 0 ? (
                  <p className="m-0 text-xs text-ink-muted">
                    尚未產生行動方案，請於上方調整權重並點擊「產生行動方案建議」。
                  </p>
                ) : (
                  <div className="space-y-3">
                    {plans.map((plan) => {
                      const decisionInput = getPlanInput(plan.plan_id);
                      return (
                        <article
                          key={plan.plan_id}
                          data-plan-id={plan.plan_id}
                          className="space-y-2.5 rounded-[var(--radius-control)] border border-rule bg-hull-wash p-3"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <div>
                              <div className="flex flex-wrap items-center gap-2">
                                <h5 className="m-0 text-sm font-bold text-ink">{plan.label}</h5>
                                <span className={APPROVAL_BADGE_CLASSES[plan.approval_level]}>
                                  {APPROVAL_LEVEL_LABELS[plan.approval_level]}
                                </span>
                                {plan.is_synthetic && (
                                  <span className="inline-flex items-center rounded-[var(--radius-badge)] border border-synthetic-border bg-synthetic-bg px-1.5 py-0.5 text-[0.7rem] font-bold text-synthetic-ink">
                                    合成成本
                                  </span>
                                )}
                              </div>
                              <p className="m-0 mt-0.5 font-mono text-[0.7rem] text-ink-muted">
                                {plan.plan_id} · {plan.action_type}
                              </p>
                            </div>
                            <div className="text-right">
                              <span className="block font-mono text-sm font-bold text-channel">
                                總分 {plan.total_score.toFixed(3)}
                              </span>
                              <span className="text-xs font-medium text-ink-muted">
                                {PLAN_STATUS_LABELS[plan.status]}
                              </span>
                            </div>
                          </div>

                          <dl className="m-0 grid grid-cols-2 gap-2 rounded-[var(--radius-badge)] bg-white p-2 text-xs sm:grid-cols-4">
                            <div>
                              <dt className="text-ink-muted">生效時間</dt>
                              <dd className="m-0 font-mono font-semibold text-ink">
                                {plan.time_to_effect_min} 分鐘
                              </dd>
                            </div>
                            <div>
                              <dt className="text-ink-muted">覆蓋增益</dt>
                              <dd className="m-0 font-mono font-semibold text-ink">
                                {(plan.coverage_gain * 100).toFixed(0)}%
                              </dd>
                            </div>
                            <div>
                              <dt className="text-ink-muted">合成成本</dt>
                              <dd className="m-0 font-mono font-semibold text-ink">
                                {plan.synthetic_cost.toFixed(1)}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-ink-muted">風險分數</dt>
                              <dd className="m-0 font-mono font-semibold text-ink">
                                {plan.risk_score.toFixed(2)}
                              </dd>
                            </div>
                          </dl>

                          {/* 可解釋因子分解表 */}
                          <div className="overflow-x-auto">
                            <table className="w-full border-collapse text-xs">
                              <thead>
                                <tr className="border-b border-rule text-left text-ink-muted">
                                  <th className="py-1 pr-2 font-semibold">因子</th>
                                  <th className="py-1 pr-2 font-semibold">原始值</th>
                                  <th className="py-1 pr-2 font-semibold">正規化</th>
                                  <th className="py-1 pr-2 font-semibold">權重</th>
                                  <th className="py-1 pr-2 font-semibold">貢獻</th>
                                  <th className="py-1 font-semibold">說明</th>
                                </tr>
                              </thead>
                              <tbody>
                                {plan.factors.map((factor) => (
                                  <tr key={factor.name} className="border-b border-rule-subtle">
                                    <td className="py-1 pr-2 font-medium text-ink">
                                      {FACTOR_LABELS[factor.name] ?? factor.name}
                                    </td>
                                    <td className="py-1 pr-2 font-mono text-ink">
                                      {factor.raw_value.toFixed(2)}
                                    </td>
                                    <td className="py-1 pr-2 font-mono text-ink">
                                      {factor.normalized_value.toFixed(2)}
                                    </td>
                                    <td className="py-1 pr-2 font-mono text-ink">
                                      {factor.weight.toFixed(2)}
                                    </td>
                                    <td className="py-1 pr-2 font-mono font-semibold text-ink">
                                      {factor.contribution.toFixed(3)}
                                    </td>
                                    <td className="py-1 text-ink-muted">{factor.note}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>

                          {plan.status === "proposed" ? (
                            <div className="flex flex-wrap items-end gap-2 border-t border-rule pt-2">
                              <label className="flex flex-col gap-1 text-xs text-ink-muted">
                                <span>審核操作者</span>
                                <input
                                  type="text"
                                  aria-label={`審核操作者 ${plan.plan_id}`}
                                  placeholder="例如 approver.a"
                                  className="w-32 rounded-[var(--radius-control)] border border-rule-strong bg-white px-2 py-1 text-xs text-ink"
                                  value={decisionInput.actor}
                                  onChange={(event) =>
                                    updatePlanInput(plan.plan_id, { actor: event.target.value })
                                  }
                                />
                              </label>
                              <label className="flex flex-col gap-1 text-xs text-ink-muted">
                                <span>審核原因</span>
                                <input
                                  type="text"
                                  aria-label={`審核原因 ${plan.plan_id}`}
                                  placeholder="填寫核准或否決理由"
                                  className="w-44 rounded-[var(--radius-control)] border border-rule-strong bg-white px-2 py-1 text-xs text-ink"
                                  value={decisionInput.reason}
                                  onChange={(event) =>
                                    updatePlanInput(plan.plan_id, { reason: event.target.value })
                                  }
                                />
                              </label>
                              <label className="flex flex-col gap-1 text-xs text-ink-muted">
                                <span>指派對象（選填）</span>
                                <input
                                  type="text"
                                  aria-label={`核准指派對象 ${plan.plan_id}`}
                                  placeholder="選填"
                                  className="w-28 rounded-[var(--radius-control)] border border-rule-strong bg-white px-2 py-1 text-xs text-ink"
                                  value={decisionInput.assignee}
                                  onChange={(event) =>
                                    updatePlanInput(plan.plan_id, { assignee: event.target.value })
                                  }
                                />
                              </label>
                              <button
                                type="button"
                                disabled={busy}
                                aria-label={`核准 ${plan.label}`}
                                onClick={() => handlePlanDecision(plan, "approve")}
                                className="cursor-pointer rounded-[var(--radius-control)] bg-success-border px-3 py-1 text-xs font-semibold text-white transition-colors hover:bg-success-ink disabled:cursor-not-allowed disabled:opacity-50"
                              >
                                核准
                              </button>
                              <button
                                type="button"
                                disabled={busy}
                                aria-label={`否決 ${plan.label}`}
                                onClick={() => handlePlanDecision(plan, "reject")}
                                className="cursor-pointer rounded-[var(--radius-control)] border border-danger-border bg-white px-3 py-1 text-xs font-semibold text-danger-ink transition-colors hover:bg-danger-bg disabled:cursor-not-allowed disabled:opacity-50"
                              >
                                否決
                              </button>
                            </div>
                          ) : (
                            <p className="m-0 border-t border-rule pt-2 text-xs text-ink-muted">
                              決策者：{plan.decided_by ?? "無"}（{plan.decided_role ?? "無"}） · 時間：
                              {formatOptionalTime(plan.decided_at)} · 理由：
                              {plan.decision_reason ?? "無"}
                              {plan.task_id !== null ? ` · 已建立任務：${plan.task_id}` : ""}
                            </p>
                          )}
                        </article>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* 不可變稽核時間軸 */}
              <div className="space-y-3 rounded-[var(--radius-frame)] border border-rule bg-hull p-4">
                <h4 className="m-0 text-sm font-bold text-ink">
                  不可變稽核時間軸（{auditEntries.length}）
                </h4>
                {auditEntries.length === 0 ? (
                  <p className="m-0 text-xs text-ink-muted">尚無稽核紀錄。</p>
                ) : (
                  <ol className="m-0 list-none space-y-2 p-0">
                    {auditEntries.map((entry) => {
                      const isDenied = entry.action === "permission_denied";
                      return (
                        <li
                          key={entry.audit_id}
                          className={[
                            "rounded-[var(--radius-control)] border p-2.5 text-xs",
                            isDenied
                              ? "border-danger-border bg-danger-bg/50"
                              : "border-rule bg-hull-wash",
                          ].join(" ")}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span
                              className={
                                isDenied ? "font-bold text-danger-ink" : "font-bold text-ink"
                              }
                            >
                              {AUDIT_ACTION_LABELS[entry.action]}
                            </span>
                            <span className="font-mono text-ink-muted">
                              {formatTime(entry.created_at)}
                            </span>
                          </div>
                          <p className="m-0 mt-1 text-ink">
                            操作者：<span className="font-mono">{entry.actor}</span>（
                            {entry.actor_role}）
                            {entry.previous_status !== null || entry.new_status !== null
                              ? ` · 狀態：${entry.previous_status ?? "無"} → ${entry.new_status ?? "無"}`
                              : ""}
                          </p>
                          <p className="m-0 mt-0.5 text-ink-muted">原因：{entry.reason}</p>
                          {entry.details.dismissal_reason_code !== undefined &&
                            entry.details.dismissal_reason_code !== null && (
                              <p className="m-0 mt-0.5 font-mono text-[0.7rem] text-ink-muted">
                                dismissal_reason_code: {entry.details.dismissal_reason_code}
                              </p>
                            )}
                          {entry.details.required_permission !== undefined &&
                            entry.details.required_permission !== null && (
                              <p className="m-0 mt-0.5 font-mono text-[0.7rem] text-danger-ink">
                                required_permission: {entry.details.required_permission}
                              </p>
                            )}
                          {entry.details.result_summary !== undefined &&
                            entry.details.result_summary !== null && (
                              <p className="m-0 mt-0.5 text-[0.7rem] text-ink">
                                執行摘要：{entry.details.result_summary}
                              </p>
                            )}
                        </li>
                      );
                    })}
                  </ol>
                )}
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
