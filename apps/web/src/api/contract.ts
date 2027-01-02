// 僅包含型別斷言，不產生執行期程式碼。
// 驗證 src/api/client.ts 與 src/api/types.ts 對齊後端 OpenAPI 產生檔（schema.generated.ts）；
// 若後端改欄位、改為可空、增刪選填欄位、改動 readonly、擴充回應列舉或出現 any，
// typecheck 必須立即失敗直到 types.ts 同步更新。
import type {
  analyzeFusionRisk,
  approveWorkflowPlan,
  createWorkflowCase,
  decideOntologyAssociation,
  escalateWorkflowSla,
  evaluateFusionBaselines,
  fetchAisAudit,
  fetchAisCoverage,
  fetchAisRegions,
  fetchAisSourcesStatus,
  fetchBatches,
  fetchDashboardSummary,
  fetchDetections,
  fetchEvaluationReport,
  fetchEventCorrelations,
  fetchEventDetail,
  fetchEventDisposition,
  fetchEventEvidence,
  fetchEvents,
  fetchFusionFeatureDictionary,
  fetchFusionInferences,
  fetchModels,
  fetchOntologyAssets,
  fetchOntologyAssociations,
  fetchOntologyEmitters,
  fetchOntologyTrackDetail,
  fetchOntologyTrackTimeline,
  fetchOntologyTracks,
  fetchPipelineRuns,
  fetchQualityReport,
  fetchQuarantine,
  fetchStations,
  fetchUnifiedAuditEvents,
  fetchVesselTrack,
  fetchVessels,
  fetchWorkflowAudit,
  fetchWorkflowCaseDetail,
  fetchWorkflowCases,
  fetchWorkflowRbacMatrix,
  mergeOntologyTracks,
  predictFusionTrack,
  recommendWorkflowPlans,
  rejectWorkflowPlan,
  revertOntologyLineage,
  runPipeline,
  runReplay,
  runReplayAbCompare,
  setAisMode,
  splitOntologyTrack,
  submitDisposition,
  syncOntology,
  transitionOntologyTrackStatus,
  transitionWorkflowCase,
  updateWorkflowTaskExecution,
} from "./client";
import type { ApiOperations, ApiSchemas } from "./schema.generated";
import type { ApiErrorBody } from "./types";

type IsAny<T> = 0 extends 1 & T ? true : false;
type IsNever<T> = [T] extends [never] ? true : false;

/** 將介面繼承、交集與 Record<K, V> 展開為等價物件型別，同時保留 readonly、選填與 any。 */
type DeepSimplify<T> = IsAny<T> extends true
  ? T
  : T extends (...args: never[]) => unknown
    ? T
    : T extends readonly unknown[]
      ? T extends unknown[]
        ? Array<DeepSimplify<T[number]>>
        : ReadonlyArray<DeepSimplify<T[number]>>
      : T extends object
        ? { [K in keyof T]: DeepSimplify<T[K]> }
        : T;

type ExactEquals<A, B> = (<T>() => T extends A ? 1 : 2) extends <T>() => T extends B ? 1 : 2
  ? true
  : false;

type StrictEquals<A, B> = ExactEquals<DeepSimplify<A>, DeepSimplify<B>>;

/** 遞迴偵測的深度上限；查詢與請求內容的巢狀不會超過此值（經驗值，現有輸入最深約 5 層），超過即停止以避免「型別過深」編譯錯誤。 */
type DeepAnyDepthLimit = [unknown, unknown, unknown, unknown, unknown, unknown, unknown, unknown];

/** T 是否與已走過的祖先型別完全相同；用於循環型別的終止，不以可賦值性判斷，避免誤跳過結構較寬鬆的子型別。 */
type IsSeenType<T, Seen> = true extends (Seen extends unknown ? ExactEquals<T, Seen> : never)
  ? true
  : false;

/**
 * 檢查單一（已由聯集拆開的）成員。
 * 已見過的祖先型別直接視為安全，否則 `{ next?: Node }` 這類循環型別只能靠深度上限才會停。
 * 到達深度上限時仍是物件或陣列代表無法再驗證，採「失敗即關閉」回報 true，避免更深處的 any 默默通過；
 * 基本型別與函式沒有內部結構，不受影響。
 */
type HasAnyDeepVisit<T, Depth extends unknown[], Seen> =
  IsSeenType<T, Seen> extends true
    ? false
    : T extends (...args: never[]) => unknown
      ? false
      : T extends object
        ? Depth["length"] extends DeepAnyDepthLimit["length"]
          ? true
          : T extends readonly (infer Element)[]
            ? HasAnyDeepMember<Element, [...Depth, unknown], Seen | T>
            : true extends {
                  [K in keyof T]-?: HasAnyDeepMember<T[K], [...Depth, unknown], Seen | T>;
                }[keyof T]
              ? true
              : false
        : false;

/**
 * 先判斷 any，再把聯集逐一成員交給 HasAnyDeepVisit；
 * 聯集必須在「已見過」檢查之前拆開，可空或選填的循環型別（`Node | null`、`next?: Node`）才會在 Seen 處停下。
 * 回傳 boolean 的聯集（可能為 true | false），由 HasAnyDeep 收斂。
 */
type HasAnyDeepMember<T, Depth extends unknown[], Seen> =
  IsAny<T> extends true ? true : T extends unknown ? HasAnyDeepVisit<T, Depth, Seen> : never;

/** 任一層的物件屬性、陣列元素或聯集成員為 any 即為 true；超過深度上限而無法驗證者同樣視為 true。 */
type HasAnyDeep<T> = true extends HasAnyDeepMember<T, [], never> ? true : false;

/** 驗證輸入物件（query / body）不含 any、不為 vacuous never、無多餘或改名鍵值，且可被操作接受。 */
type IsInputAssignable<Actual, Expected> = IsAny<Actual> extends true
  ? false
  : IsAny<Expected> extends true
    ? false
    : IsNever<Actual> extends true
      ? false
      : IsNever<Expected> extends true
        ? false
        : HasAnyDeep<Actual> extends true
          ? false
          : HasAnyDeep<Expected> extends true
            ? false
            : [keyof Actual] extends [keyof Expected]
              ? [Actual] extends [Expected]
                ? true
                : false
              : false;

type AssertTrue<T extends true> = T;
type ExpectAllTrue<T extends Record<string, true>> = T;

type EmptyQuery = Record<never, never>;

type CheckQuery<K extends keyof ApiOperations, Contract> =
  IsAny<ApiOperations[K]["query"]> extends true
    ? false
    : Contract extends { query: infer Query }
      ? IsInputAssignable<Query, ApiOperations[K]["query"]>
      : [ApiOperations[K]["query"]] extends [never]
        ? true
        : [EmptyQuery] extends [ApiOperations[K]["query"]]
          ? true
          : false;

type CheckBody<K extends keyof ApiOperations, Contract> =
  IsAny<ApiOperations[K]["body"]> extends true
    ? false
    : Contract extends { body: infer Body }
      ? IsInputAssignable<Body, ApiOperations[K]["body"]>
      : [ApiOperations[K]["body"]] extends [never]
        ? true
        : false;

type ClientOperationContracts = {
  "GET /api/vessels": {
    response: Awaited<ReturnType<typeof fetchVessels>>;
  };
  "GET /api/vessels/{mmsi}/track": {
    response: Awaited<ReturnType<typeof fetchVesselTrack>>;
    query: NonNullable<Parameters<typeof fetchVesselTrack>[1]>;
  };
  "GET /api/detections": {
    response: Awaited<ReturnType<typeof fetchDetections>>;
    query: NonNullable<Parameters<typeof fetchDetections>[0]>;
  };
  "GET /api/events": {
    response: Awaited<ReturnType<typeof fetchEvents>>;
    query: NonNullable<Parameters<typeof fetchEvents>[0]>;
  };
  "GET /api/events/{event_id}": {
    response: Awaited<ReturnType<typeof fetchEventDetail>>;
  };
  "GET /api/events/{event_id}/correlations": {
    response: Awaited<ReturnType<typeof fetchEventCorrelations>>;
    query: { offset: Parameters<typeof fetchEventCorrelations>[1] };
  };
  "GET /api/events/{event_id}/evidence": {
    response: Awaited<ReturnType<typeof fetchEventEvidence>>;
    query: { offset: Parameters<typeof fetchEventEvidence>[1] };
  };
  "GET /api/events/{event_id}/dispositions/{disposition_id}": {
    response: Awaited<ReturnType<typeof fetchEventDisposition>>;
  };
  "POST /api/events/{event_id}/disposition": {
    response: Awaited<ReturnType<typeof submitDisposition>>;
    body: Parameters<typeof submitDisposition>[1];
  };
  "GET /api/dashboard/summary": {
    response: Awaited<ReturnType<typeof fetchDashboardSummary>>;
  };
  "GET /api/stations": {
    response: Awaited<ReturnType<typeof fetchStations>>;
  };
  "GET /api/models": {
    response: Awaited<ReturnType<typeof fetchModels>>;
  };
  "GET /api/batches": {
    response: Awaited<ReturnType<typeof fetchBatches>>;
    query: NonNullable<Parameters<typeof fetchBatches>[0]>;
  };
  "GET /api/pipeline/runs": {
    response: Awaited<ReturnType<typeof fetchPipelineRuns>>;
    query: NonNullable<Parameters<typeof fetchPipelineRuns>[0]>;
  };
  "POST /api/pipeline/run": {
    response: Awaited<ReturnType<typeof runPipeline>>;
    body: {
      batch_id: Parameters<typeof runPipeline>[0];
      stage: Parameters<typeof runPipeline>[1];
    };
  };
  "GET /api/quality/report": {
    response: Awaited<ReturnType<typeof fetchQualityReport>>;
    query: { batch_id: Parameters<typeof fetchQualityReport>[0] };
  };
  "GET /api/quarantine": {
    response: Awaited<ReturnType<typeof fetchQuarantine>>;
    query: NonNullable<Parameters<typeof fetchQuarantine>[0]>;
  };
  "GET /api/evaluation/report": {
    response: Awaited<ReturnType<typeof fetchEvaluationReport>>;
    query: { batch_id: Parameters<typeof fetchEvaluationReport>[0] };
  };
  "GET /api/ais-sources/status": {
    response: Awaited<ReturnType<typeof fetchAisSourcesStatus>>;
  };
  "GET /api/ais-sources/coverage": {
    response: Awaited<ReturnType<typeof fetchAisCoverage>>;
  };
  "GET /api/ais-sources/regions": {
    response: Awaited<ReturnType<typeof fetchAisRegions>>;
  };
  "GET /api/ais-sources/audit": {
    response: Awaited<ReturnType<typeof fetchAisAudit>>;
  };
  "POST /api/ais-sources/mode": {
    response: Awaited<ReturnType<typeof setAisMode>>;
    body: Parameters<typeof setAisMode>[0];
  };
  "POST /api/ontology/sync": {
    response: Awaited<ReturnType<typeof syncOntology>>;
    body: Parameters<typeof syncOntology>[0];
  };
  "GET /api/ontology/tracks": {
    response: Awaited<ReturnType<typeof fetchOntologyTracks>>;
    query: NonNullable<Parameters<typeof fetchOntologyTracks>[0]>;
  };
  "GET /api/ontology/tracks/{track_id}": {
    response: Awaited<ReturnType<typeof fetchOntologyTrackDetail>>;
  };
  "GET /api/ontology/tracks/{track_id}/timeline": {
    response: Awaited<ReturnType<typeof fetchOntologyTrackTimeline>>;
  };
  "POST /api/ontology/tracks/{track_id}/status": {
    response: Awaited<ReturnType<typeof transitionOntologyTrackStatus>>;
    body: Parameters<typeof transitionOntologyTrackStatus>[1];
  };
  "POST /api/ontology/tracks/merge": {
    response: Awaited<ReturnType<typeof mergeOntologyTracks>>;
    body: Parameters<typeof mergeOntologyTracks>[0];
  };
  "POST /api/ontology/tracks/{track_id}/split": {
    response: Awaited<ReturnType<typeof splitOntologyTrack>>;
    body: Parameters<typeof splitOntologyTrack>[1];
  };
  "POST /api/ontology/lineage/{lineage_id}/revert": {
    response: Awaited<ReturnType<typeof revertOntologyLineage>>;
    body: Parameters<typeof revertOntologyLineage>[1];
  };
  "GET /api/ontology/associations": {
    response: Awaited<ReturnType<typeof fetchOntologyAssociations>>;
    query: NonNullable<Parameters<typeof fetchOntologyAssociations>[0]>;
  };
  "POST /api/ontology/associations/{association_id}/decision": {
    response: Awaited<ReturnType<typeof decideOntologyAssociation>>;
    body: Parameters<typeof decideOntologyAssociation>[1];
  };
  "GET /api/ontology/emitters": {
    response: Awaited<ReturnType<typeof fetchOntologyEmitters>>;
    query: NonNullable<Parameters<typeof fetchOntologyEmitters>[0]>;
  };
  "GET /api/ontology/assets": {
    response: Awaited<ReturnType<typeof fetchOntologyAssets>>;
    query: NonNullable<Parameters<typeof fetchOntologyAssets>[0]>;
  };
  "GET /api/fusion/feature-dictionary": {
    response: Awaited<ReturnType<typeof fetchFusionFeatureDictionary>>;
  };
  "POST /api/fusion/evaluate": {
    response: Awaited<ReturnType<typeof evaluateFusionBaselines>>;
    body: Parameters<typeof evaluateFusionBaselines>[0];
  };
  "POST /api/fusion/predict-track": {
    response: Awaited<ReturnType<typeof predictFusionTrack>>;
    body: Parameters<typeof predictFusionTrack>[0];
  };
  "POST /api/fusion/analyze-risk": {
    response: Awaited<ReturnType<typeof analyzeFusionRisk>>;
    body: Parameters<typeof analyzeFusionRisk>[0];
  };
  "GET /api/fusion/inferences": {
    response: Awaited<ReturnType<typeof fetchFusionInferences>>;
    query: NonNullable<Parameters<typeof fetchFusionInferences>[0]>;
  };
  "GET /api/workflow/rbac/matrix": {
    response: Awaited<ReturnType<typeof fetchWorkflowRbacMatrix>>;
  };
  "POST /api/workflow/cases": {
    response: Awaited<ReturnType<typeof createWorkflowCase>>;
    body: Parameters<typeof createWorkflowCase>[0];
  };
  "GET /api/workflow/cases": {
    response: Awaited<ReturnType<typeof fetchWorkflowCases>>;
    query: NonNullable<Parameters<typeof fetchWorkflowCases>[0]>;
  };
  "POST /api/workflow/cases/escalate-sla": {
    response: Awaited<ReturnType<typeof escalateWorkflowSla>>;
    body: Parameters<typeof escalateWorkflowSla>[0];
  };
  "GET /api/workflow/cases/{case_id}": {
    response: Awaited<ReturnType<typeof fetchWorkflowCaseDetail>>;
  };
  "POST /api/workflow/cases/{case_id}/transition": {
    response: Awaited<ReturnType<typeof transitionWorkflowCase>>;
    body: Parameters<typeof transitionWorkflowCase>[1];
  };
  "POST /api/workflow/cases/{case_id}/plans/recommend": {
    response: Awaited<ReturnType<typeof recommendWorkflowPlans>>;
    body: Parameters<typeof recommendWorkflowPlans>[1];
  };
  "POST /api/workflow/plans/{plan_id}/approve": {
    response: Awaited<ReturnType<typeof approveWorkflowPlan>>;
    body: Parameters<typeof approveWorkflowPlan>[1];
  };
  "POST /api/workflow/plans/{plan_id}/reject": {
    response: Awaited<ReturnType<typeof rejectWorkflowPlan>>;
    body: Parameters<typeof rejectWorkflowPlan>[1];
  };
  "POST /api/workflow/tasks/{task_id}/execution": {
    response: Awaited<ReturnType<typeof updateWorkflowTaskExecution>>;
    body: Parameters<typeof updateWorkflowTaskExecution>[1];
  };
  "GET /api/workflow/audit": {
    response: Awaited<ReturnType<typeof fetchWorkflowAudit>>;
    query: NonNullable<Parameters<typeof fetchWorkflowAudit>[0]>;
  };
  "POST /api/replay/run": {
    response: Awaited<ReturnType<typeof runReplay>>;
    body: Parameters<typeof runReplay>[0];
  };
  "POST /api/replay/ab-compare": {
    response: Awaited<ReturnType<typeof runReplayAbCompare>>;
    body: Parameters<typeof runReplayAbCompare>[0];
  };
  "GET /api/audit/events": {
    response: Awaited<ReturnType<typeof fetchUnifiedAuditEvents>>;
    query: NonNullable<Parameters<typeof fetchUnifiedAuditEvents>[0]>;
  };
};

/** 前端 UI 不呼叫的後端端點（批次上傳與容器探針）。 */
type UnusedOperations = "POST /api/ingest/batch" | "GET /healthz" | "GET /readyz";

export type ApiContractChecks = {
  responses: ExpectAllTrue<{
    [K in keyof ClientOperationContracts]: StrictEquals<
      ClientOperationContracts[K]["response"],
      ApiOperations[K]["response"]
    >;
  }>;
  queries: ExpectAllTrue<{
    [K in keyof ClientOperationContracts]: CheckQuery<K, ClientOperationContracts[K]>;
  }>;
  bodies: ExpectAllTrue<{
    [K in keyof ClientOperationContracts]: CheckBody<K, ClientOperationContracts[K]>;
  }>;
  allOperationsCovered: AssertTrue<
    ExactEquals<keyof ClientOperationContracts | UnusedOperations, keyof ApiOperations>
  >;
  noOperationOverlap: AssertTrue<
    ExactEquals<Extract<keyof ClientOperationContracts, UnusedOperations>, never>
  >;
  errorBody: AssertTrue<StrictEquals<ApiErrorBody, ApiSchemas["ErrorBody"]>>;
};
