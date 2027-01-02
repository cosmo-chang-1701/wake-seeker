import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  ApiError,
  approveWorkflowPlan,
  fetchWorkflowCases,
  transitionWorkflowCase,
} from "../../api/client";
import type {
  ActionPlan,
  ItemList,
  RbacMatrixResponse,
  WorkflowAuditEntry,
  WorkflowCase,
  WorkflowCaseDetailResponse,
  WorkflowTask,
} from "../../api/types";
import type { ApiData } from "../../api/useApiData";
import {
  WorkflowWorkbenchSection,
  type WorkflowWorkbenchSectionProps,
} from "./WorkflowWorkbenchSection";

function makeApiData<T>(data: T | null, overrides: Partial<ApiData<T>> = {}): ApiData<T> {
  return {
    data,
    error: null,
    loading: false,
    requestedAt: data === null ? null : 1,
    reload: vi.fn(),
    ...overrides,
  };
}

const RBAC_MATRIX: RbacMatrixResponse = {
  all_permissions: [
    "workflow:read",
    "workflow:triage",
    "workflow:assign",
    "workflow:monitor",
    "workflow:resolve",
    "workflow:dismiss",
    "workflow:escalate",
    "coa:propose",
    "coa:approve_low",
    "coa:approve_medium",
    "coa:approve_high",
    "task:execute",
    "audit:read",
  ],
  roles: [
    { role: "viewer", permissions: ["workflow:read", "audit:read"] },
    {
      role: "operator",
      permissions: [
        "workflow:read",
        "workflow:triage",
        "workflow:assign",
        "workflow:monitor",
        "workflow:resolve",
        "workflow:dismiss",
        "coa:propose",
        "coa:approve_low",
        "task:execute",
        "audit:read",
      ],
    },
    {
      role: "approver",
      permissions: [
        "workflow:read",
        "workflow:triage",
        "workflow:assign",
        "workflow:monitor",
        "workflow:resolve",
        "workflow:dismiss",
        "workflow:escalate",
        "coa:propose",
        "coa:approve_low",
        "coa:approve_medium",
        "coa:approve_high",
        "audit:read",
      ],
    },
    {
      role: "admin",
      permissions: [
        "workflow:read",
        "workflow:triage",
        "workflow:assign",
        "workflow:monitor",
        "workflow:resolve",
        "workflow:dismiss",
        "workflow:escalate",
        "coa:propose",
        "coa:approve_low",
        "coa:approve_medium",
        "coa:approve_high",
        "task:execute",
        "audit:read",
      ],
    },
  ],
};

const CASE_HIGH_OVERDUE: WorkflowCase = {
  case_id: "cas-00000000000000a1",
  event_id: "evt-0000000000000001",
  track_id: "trk-0000000000000001",
  title: "外海 AIS 長時中斷案件",
  severity: "high",
  status: "new",
  assignee: null,
  dismissal_reason_code: null,
  lat: 24.25,
  lon: 120.15,
  source: "synthetic",
  station: "ST-TW-1",
  position_at: "2026-02-01T01:00:00Z",
  age_s: 120.4,
  sla_due_at: "2026-02-01T01:15:00Z",
  sla_due_at_ms: 1769908500000,
  sla_overdue: true,
  escalated: true,
  escalated_at: "2026-02-01T01:20:00Z",
  created_by: "system",
  created_at: "2026-02-01T01:00:00Z",
  updated_at: "2026-02-01T01:20:00Z",
};

const CASE_MEDIUM_MONITORING: WorkflowCase = {
  ...CASE_HIGH_OVERDUE,
  case_id: "cas-00000000000000b2",
  title: "港區低速徘徊複查",
  severity: "medium",
  status: "monitoring",
  assignee: "operator.b",
  lat: 23.85,
  lon: 119.75,
  sla_overdue: false,
  escalated: false,
  escalated_at: null,
};

const CASE_LOW_NO_COORDS: WorkflowCase = {
  ...CASE_HIGH_OVERDUE,
  case_id: "cas-00000000000000c3",
  title: "感測站心跳延遲紀錄",
  severity: "low",
  status: "triaged",
  lat: null,
  lon: null,
  sla_overdue: false,
  escalated: false,
  escalated_at: null,
};

function makePlan(overrides: Partial<ActionPlan> = {}): ActionPlan {
  return {
    plan_id: "pln-0000000000000001",
    case_id: CASE_HIGH_OVERDUE.case_id,
    action_type: "dispatch_uav",
    label: "派遣民用無人機進行影像觀測確認",
    time_to_effect_min: 20,
    coverage_gain: 0.92,
    synthetic_cost: 72,
    risk_score: 0.45,
    total_score: 0.621,
    approval_level: "high",
    status: "proposed",
    weights: {
      coverage_weight: 0.35,
      speed_weight: 0.25,
      cost_weight: 0.2,
      risk_weight: 0.2,
    },
    factors: [
      {
        name: "coverage_gain",
        raw_value: 0.92,
        normalized_value: 0.92,
        weight: 0.35,
        contribution: 0.322,
        note: "提供局域光學影像覆蓋",
      },
      {
        name: "time_to_effect_min",
        raw_value: 20,
        normalized_value: 0.6667,
        weight: 0.25,
        contribution: 0.1667,
        note: "含起降檢查約 20 分鐘",
      },
      {
        name: "synthetic_cost",
        raw_value: 72,
        normalized_value: 0.28,
        weight: 0.2,
        contribution: 0.056,
        note: "高合成成本",
      },
      {
        name: "risk_score",
        raw_value: 0.45,
        normalized_value: 0.55,
        weight: 0.2,
        contribution: 0.11,
        note: "需評估空域許可與天候",
      },
    ],
    is_synthetic: true,
    proposed_by: "operator.a",
    proposed_at: "2026-02-01T01:05:00Z",
    decided_by: null,
    decided_role: null,
    decided_at: null,
    decision_reason: null,
    task_id: null,
    ...overrides,
  };
}

const FIVE_PLANS: ActionPlan[] = [
  makePlan(),
  makePlan({
    plan_id: "pln-0000000000000002",
    action_type: "notify_patrol_vessel",
    label: "通報海巡／港務巡防船隻協查",
    time_to_effect_min: 35,
    coverage_gain: 0.88,
    synthetic_cost: 82,
    risk_score: 0.38,
    total_score: 0.57,
    approval_level: "high",
  }),
  makePlan({
    plan_id: "pln-0000000000000003",
    action_type: "increase_sampling",
    label: "提高民用感測與 AIS 取樣頻率",
    time_to_effect_min: 5,
    coverage_gain: 0.58,
    synthetic_cost: 18,
    risk_score: 0.12,
    total_score: 0.77,
    approval_level: "medium",
  }),
  makePlan({
    plan_id: "pln-0000000000000004",
    action_type: "contact_port",
    label: "聯繫鄰近港務與航政單位核對申報",
    time_to_effect_min: 15,
    coverage_gain: 0.64,
    synthetic_cost: 24,
    risk_score: 0.1,
    total_score: 0.74,
    approval_level: "medium",
  }),
  makePlan({
    plan_id: "pln-0000000000000005",
    action_type: "continue_monitoring",
    label: "維持常態監控與自動紀錄",
    time_to_effect_min: 1,
    coverage_gain: 0.3,
    synthetic_cost: 5,
    risk_score: 0.52,
    total_score: 0.63,
    approval_level: "low",
  }),
];

const LINKED_TASK: WorkflowTask = {
  task_id: "tsk-0000000000000099",
  event_id: CASE_HIGH_OVERDUE.event_id,
  asset_id: null,
  assignee: "field.team",
  status: "approved",
  approval_record: {
    case_id: CASE_HIGH_OVERDUE.case_id,
    plan_id: "pln-0000000000000001",
    action_type: "dispatch_uav",
    approval_level: "high",
    decided_by: "approver.a",
    decided_role: "approver",
    decided_at: "2026-02-01T01:10:00Z",
    decision_reason: "核准觀測",
  },
  created_by: "approver.a",
  created_at: "2026-02-01T01:10:00Z",
  updated_at: "2026-02-01T01:10:00Z",
  reason: "核准觀測",
  schema_version: 1,
};

const AUDIT_ENTRIES: WorkflowAuditEntry[] = [
  {
    audit_id: "aud-0000000000000001",
    case_id: CASE_HIGH_OVERDUE.case_id,
    plan_id: "pln-0000000000000001",
    task_id: null,
    action: "permission_denied",
    actor: "operator.a",
    actor_role: "operator",
    previous_status: "proposed",
    new_status: null,
    reason: "操作員無權核准高風險方案",
    details: { required_permission: "coa:approve_high" },
    created_at: "2026-02-01T01:08:00Z",
  },
  {
    audit_id: "aud-0000000000000002",
    case_id: CASE_HIGH_OVERDUE.case_id,
    plan_id: null,
    task_id: null,
    action: "sla_escalated",
    actor: "approver.a",
    actor_role: "approver",
    previous_status: "new",
    new_status: "new",
    reason: "高嚴重度逾時升級",
    details: { severity: "high" },
    created_at: "2026-02-01T01:20:00Z",
  },
];

function renderWorkbench(overrides: Partial<WorkflowWorkbenchSectionProps> = {}) {
  const casesData: ItemList<WorkflowCase> = {
    items: [CASE_HIGH_OVERDUE, CASE_MEDIUM_MONITORING, CASE_LOW_NO_COORDS],
    total: 3,
  };
  const detailData: WorkflowCaseDetailResponse = {
    case: CASE_HIGH_OVERDUE,
    plans: FIVE_PLANS,
    tasks: [],
    audit: AUDIT_ENTRIES,
  };

  const props: WorkflowWorkbenchSectionProps = {
    actorRole: "operator",
    onActorRoleChange: vi.fn(),
    rbacMatrix: makeApiData(RBAC_MATRIX),
    cases: makeApiData(casesData),
    selectedCaseId: CASE_HIGH_OVERDUE.case_id,
    onSelectCase: vi.fn(),
    detail: makeApiData(detailData),
    onEscalateSla: vi.fn().mockResolvedValue(undefined),
    onTransitionCase: vi.fn().mockResolvedValue(undefined),
    onRecommendPlans: vi.fn().mockResolvedValue(undefined),
    onApprovePlan: vi.fn().mockResolvedValue(undefined),
    onRejectPlan: vi.fn().mockResolvedValue(undefined),
    onUpdateTaskExecution: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };

  render(<WorkflowWorkbenchSection {...props} />);
  return props;
}

describe("WorkflowWorkbenchSection", () => {
  it("切換 RBAC 角色並驗證 API client 會帶上 X-Actor-Role 標頭", async () => {
    const props = renderWorkbench({ actorRole: "operator" });
    expect(screen.getByText("X-Actor-Role: operator")).toBeDefined();
    expect(screen.getByText("目前角色權限數：10")).toBeDefined();

    fireEvent.change(screen.getByLabelText("工作流角色（RBAC 測試）"), {
      target: { value: "approver" },
    });
    expect(props.onActorRoleChange).toHaveBeenCalledWith("approver");

    const fetchMock = vi
      .fn<typeof fetch>()
      .mockImplementation(async () => Response.json({ items: [], total: 0 }));
    vi.stubGlobal("fetch", fetchMock);
    try {
      await fetchWorkflowCases({}, "approver");
      await transitionWorkflowCase(
        CASE_HIGH_OVERDUE.case_id,
        { target_status: "triaged", actor: "op", reason: "初審" },
        "operator",
      );
      await approveWorkflowPlan(
        "pln-0000000000000001",
        { actor: "ap", reason: "核准" },
        "approver",
      );

      const headersList = fetchMock.mock.calls.map(
        ([, init]) => init?.headers as Record<string, string>,
      );
      expect(headersList[0]).toMatchObject({ "X-Actor-Role": "approver" });
      expect(headersList[1]).toMatchObject({ "X-Actor-Role": "operator" });
      expect(headersList[2]).toMatchObject({ "X-Actor-Role": "approver" });
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("看板（6 欄）、SVG 地圖標記與案件明細同步連動，且不繪製無座標案件", () => {
    const { container } = render(
      <WorkflowWorkbenchSection
        actorRole="operator"
        onActorRoleChange={vi.fn()}
        rbacMatrix={makeApiData(RBAC_MATRIX)}
        cases={makeApiData({
          items: [CASE_HIGH_OVERDUE, CASE_MEDIUM_MONITORING, CASE_LOW_NO_COORDS],
          total: 3,
        })}
        selectedCaseId={CASE_HIGH_OVERDUE.case_id}
        onSelectCase={vi.fn()}
        detail={makeApiData({
          case: CASE_HIGH_OVERDUE,
          plans: [],
          tasks: [],
          audit: [],
        })}
        onEscalateSla={vi.fn().mockResolvedValue(undefined)}
        onTransitionCase={vi.fn().mockResolvedValue(undefined)}
        onRecommendPlans={vi.fn().mockResolvedValue(undefined)}
        onApprovePlan={vi.fn().mockResolvedValue(undefined)}
        onRejectPlan={vi.fn().mockResolvedValue(undefined)}
        onUpdateTaskExecution={vi.fn().mockResolvedValue(undefined)}
      />,
    );

    expect(container.querySelectorAll("[data-kanban-column]")).toHaveLength(6);
    expect(container.querySelectorAll("[data-map-pin]")).toHaveLength(2);
    expect(screen.getByText(/另有 1 筆無座標案件未繪製/)).toBeDefined();

    // 逾期與已升級徽章高亮顯示
    expect(screen.getAllByText("SLA 逾期").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("已升級").length).toBeGreaterThanOrEqual(2);
  });

  it("點擊看板卡片或 SVG 地圖標記皆會同步觸發 onSelectCase", () => {
    const onSelectCase = vi.fn();
    renderWorkbench({ onSelectCase });

    const pin = screen.getByRole("button", {
      name: new RegExp(`選取案件 ${CASE_MEDIUM_MONITORING.case_id}`),
    });
    fireEvent.click(pin);
    expect(onSelectCase).toHaveBeenCalledWith(CASE_MEDIUM_MONITORING.case_id);

    const card = screen
      .getByText("港區低速徘徊複查")
      .closest("button");
    expect(card).not.toBeNull();
    fireEvent.click(card as HTMLButtonElement);
    expect(onSelectCase).toHaveBeenCalledTimes(2);
    expect(onSelectCase).toHaveBeenLastCalledWith(CASE_MEDIUM_MONITORING.case_id);
  });

  it("轉移至 dismissed 狀態必須選擇 dismissal_reason_code", async () => {
    const props = renderWorkbench();

    fireEvent.change(screen.getByLabelText("目標狀態"), { target: { value: "dismissed" } });
    fireEvent.change(screen.getByLabelText("轉移操作者"), { target: { value: "operator.a" } });
    fireEvent.change(screen.getByLabelText("轉移原因"), { target: { value: "重複通報" } });

    fireEvent.click(screen.getByRole("button", { name: "執行狀態轉移" }));
    expect(await screen.findByRole("alert")).toBeDefined();
    expect(screen.getByRole("alert").textContent).toMatch(/dismissed.*駁回原因碼/);
    expect(props.onTransitionCase).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("駁回原因碼"), {
      target: { value: "duplicate_event" },
    });
    fireEvent.click(screen.getByRole("button", { name: "執行狀態轉移" }));

    await waitFor(() => {
      expect(props.onTransitionCase).toHaveBeenCalledWith(CASE_HIGH_OVERDUE.case_id, {
        target_status: "dismissed",
        actor: "operator.a",
        reason: "重複通報",
        expected_status: "new",
        dismissal_reason_code: "duplicate_event",
      });
    });
  });

  it("可調整 COA 權重產生 5 個民用方案建議並呈現可解釋因子明細", async () => {
    const props = renderWorkbench();

    fireEvent.change(screen.getByLabelText("覆蓋增益權重"), { target: { value: "0.5" } });
    fireEvent.change(screen.getByLabelText("生效速度權重"), { target: { value: "0.2" } });
    fireEvent.change(screen.getByLabelText("合成成本權重"), { target: { value: "0.1" } });
    fireEvent.change(screen.getByLabelText("作業風險權重"), { target: { value: "0.2" } });
    fireEvent.change(screen.getByLabelText("建議操作者"), { target: { value: "operator.a" } });

    fireEvent.click(screen.getByRole("button", { name: "產生行動方案建議" }));

    await waitFor(() => {
      expect(props.onRecommendPlans).toHaveBeenCalledWith(CASE_HIGH_OVERDUE.case_id, {
        actor: "operator.a",
        weights: {
          coverage_weight: 0.5,
          speed_weight: 0.2,
          cost_weight: 0.1,
          risk_weight: 0.2,
        },
      });
    });

    expect(screen.getByText("候選民用行動方案（5）")).toBeDefined();
    const firstPlan = screen.getByText("派遣民用無人機進行影像觀測確認").closest("article");
    expect(firstPlan).not.toBeNull();
    const planScope = within(firstPlan as HTMLElement);
    expect(planScope.getByText("20 分鐘")).toBeDefined();
    expect(planScope.getByText("92%")).toBeDefined();
    expect(planScope.getByText("72.0")).toBeDefined();
    expect(planScope.getAllByText("0.45").length).toBeGreaterThanOrEqual(1);
    const factorTable = within(planScope.getByRole("table"));
    expect(factorTable.getByText("覆蓋增益")).toBeDefined();
    expect(factorTable.getByText("提供局域光學影像覆蓋")).toBeDefined();
  });

  it("operator 嘗試核准高風險方案時不隱藏按鈕，並於 role=alert 顯示 403 permission_denied", async () => {
    const onApprovePlan = vi
      .fn()
      .mockRejectedValue(
        new ApiError(403, "permission_denied", "角色 operator 缺少權限 coa:approve_high"),
      );
    renderWorkbench({ actorRole: "operator", onApprovePlan });

    fireEvent.change(screen.getByLabelText("審核操作者 pln-0000000000000001"), {
      target: { value: "operator.a" },
    });
    fireEvent.change(screen.getByLabelText("審核原因 pln-0000000000000001"), {
      target: { value: "嘗試核准" },
    });

    const approveBtn = screen.getByRole("button", { name: "核准 派遣民用無人機進行影像觀測確認" });
    expect((approveBtn as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(approveBtn);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("403 permission_denied");
    expect(alert.textContent).toContain("coa:approve_high");
  });

  it("approver 核准建立任務後，可透過執行回填表單更新任務執行狀態", async () => {
    const onApprovePlan = vi.fn().mockResolvedValue(undefined);
    const onUpdateTaskExecution = vi.fn().mockResolvedValue(undefined);

    const approvedPlan = makePlan({
      status: "approved",
      decided_by: "approver.a",
      decided_role: "approver",
      decided_at: "2026-02-01T01:10:00Z",
      decision_reason: "核准觀測",
      task_id: LINKED_TASK.task_id,
    });

    renderWorkbench({
      actorRole: "approver",
      onApprovePlan,
      onUpdateTaskExecution,
      detail: makeApiData({
        case: CASE_HIGH_OVERDUE,
        plans: [approvedPlan],
        tasks: [LINKED_TASK],
        audit: AUDIT_ENTRIES,
      }),
    });

    expect(screen.getByText(/已建立任務：tsk-0000000000000099/)).toBeDefined();

    fireEvent.change(screen.getByLabelText(`執行狀態 ${LINKED_TASK.task_id}`), {
      target: { value: "completed" },
    });
    fireEvent.change(screen.getByLabelText(`回填操作者 ${LINKED_TASK.task_id}`), {
      target: { value: "operator.field" },
    });
    fireEvent.change(screen.getByLabelText(`執行結果摘要 ${LINKED_TASK.task_id}`), {
      target: { value: "已完成光學確認，目標航向穩定" },
    });

    fireEvent.click(screen.getByRole("button", { name: "回填執行結果" }));

    await waitFor(() => {
      expect(onUpdateTaskExecution).toHaveBeenCalledWith(LINKED_TASK.task_id, {
        status: "completed",
        actor: "operator.field",
        result_summary: "已完成光學確認，目標航向穩定",
        assignee: "field.team",
      });
    });
  });

  it("不可變稽核時間軸以 UTC 格式呈現時間並標示 permission_denied", () => {
    renderWorkbench();

    expect(screen.getByText("不可變稽核時間軸（2）")).toBeDefined();
    expect(screen.getByText("權限拒絕（403）")).toBeDefined();
    expect(screen.getByText("required_permission: coa:approve_high")).toBeDefined();
    expect(screen.getByText("2026-02-01 01:08:00 UTC")).toBeDefined();
    expect(screen.getAllByText("2026-02-01 01:20:00 UTC").length).toBeGreaterThanOrEqual(1);
  });
});
