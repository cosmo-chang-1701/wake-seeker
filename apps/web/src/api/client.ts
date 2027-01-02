import type {
  AbCompareReportResponse,
  AbCompareRequest,
  ActionPlan,
  AisAuditResponse,
  AisCoverageResponse,
  AisModeUpdateRequest,
  AisModeUpdateResponse,
  AisRegionsResponse,
  AisSourcesStatusResponse,
  AnalyzeRiskRequest,
  ApiErrorBody,
  ApprovePlanRequest,
  ApprovePlanResponse,
  AssetItem,
  AssociationDecisionRequest,
  BatchItem,
  BatchQuery,
  ComparisonReportResponse,
  CorrelationEvidence,
  CreateWorkflowCaseRequest,
  DashboardSummary,
  Detection,
  DetectionQuery,
  DispositionRecord,
  DispositionRequest,
  DispositionResult,
  EmitterItem,
  EscalateSlaRequest,
  EscalateSlaResponse,
  EvaluateRequest,
  EvaluationReport,
  EventDetail,
  EventQuery,
  EventSummary,
  FeatureDictionaryResponse,
  GapEvidence,
  InferenceRecord,
  InferencesQuery,
  ItemList,
  LineageEvent,
  LineageRevertRequest,
  ModelItem,
  OntologyAssociationsQuery,
  OntologyPageQuery,
  OntologySyncRequest,
  OntologySyncResponse,
  OntologyTracksQuery,
  PipelineRunQuery,
  PipelineRunResponse,
  PredictTrackRequest,
  PredictTrackResponse,
  ProcessingStage,
  QualityReport,
  QuarantineItem,
  QuarantineQuery,
  RbacMatrixResponse,
  RbacRole,
  RecommendPlansRequest,
  RecommendPlansResponse,
  RejectPlanRequest,
  ReplayReportResponse,
  ReplayRunRequest,
  RiskAssessmentResponse,
  RunRecord,
  StationList,
  TrackAssociation,
  TrackDetail,
  TrackMergeRequest,
  TrackMergeResponse,
  TrackQuery,
  TrackSplitRequest,
  TrackSplitResponse,
  TrackStatusChangeResponse,
  TrackStatusRequest,
  TrackSummary,
  TrackTimelineResponse,
  TransitionCaseRequest,
  UnifiedAuditListResponse,
  UnifiedAuditQuery,
  UpdateTaskExecutionRequest,
  Vessel,
  VesselTrack,
  VersionedItemList,
  WorkflowAuditEntry,
  WorkflowAuditQuery,
  WorkflowCase,
  WorkflowCaseDetailResponse,
  WorkflowCasesQuery,
  WorkflowTask,
} from "./types";

export class ApiError extends Error {
  /** HTTP 狀態碼；未收到回應時為 0 */
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

/** upstream_* 為 nginx.conf 自訂的 504／502 錯誤代碼 */
const UNKNOWN_RESULT_CODES = new Set([
  "network_error",
  "invalid_response",
  "upstream_timeout",
  "upstream_unavailable",
]);

/** 沒有收到後端的處理結果（含反向代理回覆的逾時與連線中斷），請求可能已經生效，不可斷言失敗 */
export function isResultUnknown(error: ApiError): boolean {
  return UNKNOWN_RESULT_CODES.has(error.code);
}

function withQuery(path: string, query: Record<string, string | number | boolean | null | undefined>): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query)) {
    // 未設定的篩選條件不送出，避免後端把空字串或 null 當成條件值
    if (value !== undefined && value !== null && value !== "") {
      params.set(name, String(value));
    }
  }
  const search = params.toString();
  return search === "" ? path : `${path}?${search}`;
}

function isErrorBody(body: unknown): body is ApiErrorBody {
  if (typeof body !== "object" || body === null || !("error" in body)) {
    return false;
  }
  const { error } = body;
  return (
    typeof error === "object" &&
    error !== null &&
    "code" in error &&
    typeof error.code === "string" &&
    "message" in error &&
    typeof error.message === "string"
  );
}

async function request<T>(path: string, init: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch (cause) {
    // 主動取消不是錯誤，原樣拋出讓呼叫端辨識
    if (init.signal?.aborted) {
      throw cause;
    }
    throw new ApiError(0, "network_error", "無法連線到伺服器，請確認網路與服務狀態。");
  }

  let body: unknown;
  try {
    body = await response.json();
  } catch (cause) {
    if (init.signal?.aborted) {
      throw cause;
    }
    throw new ApiError(
      response.status,
      "invalid_response",
      `伺服器回應格式無法解讀（HTTP ${response.status}）。`,
    );
  }

  if (!response.ok) {
    if (isErrorBody(body)) {
      throw new ApiError(response.status, body.error.code, body.error.message);
    }
    throw new ApiError(response.status, "invalid_response", `請求失敗（HTTP ${response.status}）。`);
  }
  return body as T;
}

function get<T>(path: string, signal?: AbortSignal, extraHeaders?: Record<string, string>): Promise<T> {
  return request<T>(path, { signal, headers: { Accept: "application/json", ...extraHeaders } });
}

function post<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json", ...extraHeaders },
    body: JSON.stringify(body),
    signal,
  });
}

function roleHeaders(actorRole?: RbacRole): Record<string, string> | undefined {
  return actorRole !== undefined ? { "X-Actor-Role": actorRole } : undefined;
}

export function fetchVessels(signal?: AbortSignal): Promise<ItemList<Vessel>> {
  return get("/api/vessels", signal);
}

export function fetchVesselTrack(
  mmsi: string,
  query: TrackQuery = {},
  signal?: AbortSignal,
): Promise<VesselTrack> {
  return get(withQuery(`/api/vessels/${encodeURIComponent(mmsi)}/track`, { ...query }), signal);
}

export function fetchDetections(
  query: DetectionQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<Detection>> {
  return get(withQuery("/api/detections", { ...query }), signal);
}

export function fetchEvents(
  query: EventQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<EventSummary>> {
  return get(withQuery("/api/events", { ...query }), signal);
}

export function fetchEventDetail(eventId: string, signal?: AbortSignal): Promise<EventDetail> {
  return get(`/api/events/${encodeURIComponent(eventId)}`, signal);
}

export function fetchEventCorrelations(
  eventId: string,
  offset: number,
  signal?: AbortSignal,
): Promise<VersionedItemList<CorrelationEvidence>> {
  const path = `/api/events/${encodeURIComponent(eventId)}/correlations`;
  return get(withQuery(path, { offset }), signal);
}

export function fetchEventEvidence(
  eventId: string,
  offset: number,
  signal?: AbortSignal,
): Promise<VersionedItemList<GapEvidence>> {
  const path = `/api/events/${encodeURIComponent(eventId)}/evidence`;
  return get(withQuery(path, { offset }), signal);
}

export function fetchEventDisposition(
  eventId: string,
  dispositionId: string,
  signal?: AbortSignal,
): Promise<DispositionRecord> {
  const event = encodeURIComponent(eventId);
  return get(`/api/events/${event}/dispositions/${encodeURIComponent(dispositionId)}`, signal);
}

export function submitDisposition(
  eventId: string,
  disposition: DispositionRequest,
  signal?: AbortSignal,
): Promise<DispositionResult> {
  return post(`/api/events/${encodeURIComponent(eventId)}/disposition`, disposition, signal);
}

export function fetchDashboardSummary(signal?: AbortSignal): Promise<DashboardSummary> {
  return get("/api/dashboard/summary", signal);
}

export function fetchStations(signal?: AbortSignal): Promise<StationList> {
  return get("/api/stations", signal);
}

export function fetchModels(signal?: AbortSignal): Promise<ItemList<ModelItem>> {
  return get("/api/models", signal);
}

export function fetchBatches(
  query: BatchQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<BatchItem>> {
  return get(withQuery("/api/batches", { ...query }), signal);
}

export function fetchPipelineRuns(
  query: PipelineRunQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<RunRecord>> {
  return get(withQuery("/api/pipeline/runs", { ...query }), signal);
}

/** 未指定階段時重跑落地之後的所有階段 */
export function runPipeline(
  batchId: string,
  stage?: ProcessingStage,
  signal?: AbortSignal,
): Promise<PipelineRunResponse> {
  // JSON.stringify 會略去 undefined，未指定階段時請求不帶 stage
  return post("/api/pipeline/run", { batch_id: batchId, stage }, signal);
}

export function fetchQualityReport(batchId: string, signal?: AbortSignal): Promise<QualityReport> {
  return get(withQuery("/api/quality/report", { batch_id: batchId }), signal);
}

export function fetchQuarantine(
  query: QuarantineQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<QuarantineItem>> {
  return get(withQuery("/api/quarantine", { ...query }), signal);
}

export function fetchEvaluationReport(
  batchId: string,
  signal?: AbortSignal,
): Promise<EvaluationReport> {
  return get(withQuery("/api/evaluation/report", { batch_id: batchId }), signal);
}

export function fetchAisSourcesStatus(signal?: AbortSignal): Promise<AisSourcesStatusResponse> {
  return get("/api/ais-sources/status", signal);
}

export function fetchAisCoverage(signal?: AbortSignal): Promise<AisCoverageResponse> {
  return get("/api/ais-sources/coverage", signal);
}

export function fetchAisRegions(signal?: AbortSignal): Promise<AisRegionsResponse> {
  return get("/api/ais-sources/regions", signal);
}

export function fetchAisAudit(signal?: AbortSignal): Promise<AisAuditResponse> {
  return get("/api/ais-sources/audit", signal);
}

export function setAisMode(
  payload: AisModeUpdateRequest,
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<AisModeUpdateResponse> {
  return post("/api/ais-sources/mode", payload, signal, roleHeaders(actorRole));
}

export function syncOntology(
  payload: OntologySyncRequest,
  signal?: AbortSignal,
): Promise<OntologySyncResponse> {
  return post("/api/ontology/sync", payload, signal);
}

export function fetchOntologyTracks(
  query: OntologyTracksQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<TrackSummary>> {
  return get(withQuery("/api/ontology/tracks", { ...query }), signal);
}

export function fetchOntologyTrackDetail(
  trackId: string,
  signal?: AbortSignal,
): Promise<TrackDetail> {
  return get(`/api/ontology/tracks/${encodeURIComponent(trackId)}`, signal);
}

export function fetchOntologyTrackTimeline(
  trackId: string,
  signal?: AbortSignal,
): Promise<TrackTimelineResponse> {
  return get(`/api/ontology/tracks/${encodeURIComponent(trackId)}/timeline`, signal);
}

export function transitionOntologyTrackStatus(
  trackId: string,
  payload: TrackStatusRequest,
  signal?: AbortSignal,
): Promise<TrackStatusChangeResponse> {
  return post(`/api/ontology/tracks/${encodeURIComponent(trackId)}/status`, payload, signal);
}

export function mergeOntologyTracks(
  payload: TrackMergeRequest,
  signal?: AbortSignal,
): Promise<TrackMergeResponse> {
  return post("/api/ontology/tracks/merge", payload, signal);
}

export function splitOntologyTrack(
  trackId: string,
  payload: TrackSplitRequest,
  signal?: AbortSignal,
): Promise<TrackSplitResponse> {
  return post(`/api/ontology/tracks/${encodeURIComponent(trackId)}/split`, payload, signal);
}

export function revertOntologyLineage(
  lineageId: string,
  payload: LineageRevertRequest,
  signal?: AbortSignal,
): Promise<LineageEvent> {
  return post(`/api/ontology/lineage/${encodeURIComponent(lineageId)}/revert`, payload, signal);
}

export function fetchOntologyAssociations(
  query: OntologyAssociationsQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<TrackAssociation>> {
  return get(withQuery("/api/ontology/associations", { ...query }), signal);
}

export function decideOntologyAssociation(
  associationId: string,
  payload: AssociationDecisionRequest,
  signal?: AbortSignal,
): Promise<TrackAssociation> {
  return post(
    `/api/ontology/associations/${encodeURIComponent(associationId)}/decision`,
    payload,
    signal,
  );
}

export function fetchOntologyEmitters(
  query: OntologyPageQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<EmitterItem>> {
  return get(withQuery("/api/ontology/emitters", { ...query }), signal);
}

export function fetchOntologyAssets(
  query: OntologyPageQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<AssetItem>> {
  return get(withQuery("/api/ontology/assets", { ...query }), signal);
}

// ── M6 融合特徵、基線評估、預測與風險評估 ──────────────────────────

export function fetchFusionFeatureDictionary(
  signal?: AbortSignal,
): Promise<FeatureDictionaryResponse> {
  return get("/api/fusion/feature-dictionary", signal);
}

export function evaluateFusionBaselines(
  payload: EvaluateRequest,
  signal?: AbortSignal,
): Promise<ComparisonReportResponse> {
  return post("/api/fusion/evaluate", payload, signal);
}

export function predictFusionTrack(
  payload: PredictTrackRequest,
  signal?: AbortSignal,
): Promise<PredictTrackResponse> {
  return post("/api/fusion/predict-track", payload, signal);
}

export function analyzeFusionRisk(
  payload: AnalyzeRiskRequest,
  signal?: AbortSignal,
): Promise<RiskAssessmentResponse> {
  return post("/api/fusion/analyze-risk", payload, signal);
}

export function fetchFusionInferences(
  query: InferencesQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<InferenceRecord>> {
  return get(withQuery("/api/fusion/inferences", { ...query }), signal);
}

// ── M7 輕量 RBAC、決策工作流與民用行動方案（COA） ──────────────────

export function fetchWorkflowRbacMatrix(
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<RbacMatrixResponse> {
  return get("/api/workflow/rbac/matrix", signal, roleHeaders(actorRole));
}

export function createWorkflowCase(
  payload: CreateWorkflowCaseRequest,
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<WorkflowCase> {
  return post("/api/workflow/cases", payload, signal, roleHeaders(actorRole));
}

export function fetchWorkflowCases(
  query: WorkflowCasesQuery = {},
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<ItemList<WorkflowCase>> {
  return get(withQuery("/api/workflow/cases", { ...query }), signal, roleHeaders(actorRole));
}

export function escalateWorkflowSla(
  payload: EscalateSlaRequest,
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<EscalateSlaResponse> {
  return post("/api/workflow/cases/escalate-sla", payload, signal, roleHeaders(actorRole));
}

export function fetchWorkflowCaseDetail(
  caseId: string,
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<WorkflowCaseDetailResponse> {
  return get(
    `/api/workflow/cases/${encodeURIComponent(caseId)}`,
    signal,
    roleHeaders(actorRole),
  );
}

export function transitionWorkflowCase(
  caseId: string,
  payload: TransitionCaseRequest,
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<WorkflowCase> {
  return post(
    `/api/workflow/cases/${encodeURIComponent(caseId)}/transition`,
    payload,
    signal,
    roleHeaders(actorRole),
  );
}

export function recommendWorkflowPlans(
  caseId: string,
  payload: RecommendPlansRequest,
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<RecommendPlansResponse> {
  return post(
    `/api/workflow/cases/${encodeURIComponent(caseId)}/plans/recommend`,
    payload,
    signal,
    roleHeaders(actorRole),
  );
}

export function approveWorkflowPlan(
  planId: string,
  payload: ApprovePlanRequest,
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<ApprovePlanResponse> {
  return post(
    `/api/workflow/plans/${encodeURIComponent(planId)}/approve`,
    payload,
    signal,
    roleHeaders(actorRole),
  );
}

export function rejectWorkflowPlan(
  planId: string,
  payload: RejectPlanRequest,
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<ActionPlan> {
  return post(
    `/api/workflow/plans/${encodeURIComponent(planId)}/reject`,
    payload,
    signal,
    roleHeaders(actorRole),
  );
}

export function updateWorkflowTaskExecution(
  taskId: string,
  payload: UpdateTaskExecutionRequest,
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<WorkflowTask> {
  return post(
    `/api/workflow/tasks/${encodeURIComponent(taskId)}/execution`,
    payload,
    signal,
    roleHeaders(actorRole),
  );
}

export function fetchWorkflowAudit(
  query: WorkflowAuditQuery = {},
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<ItemList<WorkflowAuditEntry>> {
  return get(withQuery("/api/workflow/audit", { ...query }), signal, roleHeaders(actorRole));
}

// ── M8 情境重播、A/B 比較與統一 RBAC 稽核遮罩 ──────────────────────

export function runReplay(
  payload: ReplayRunRequest,
  signal?: AbortSignal,
): Promise<ReplayReportResponse> {
  return post("/api/replay/run", payload, signal);
}

export function runReplayAbCompare(
  payload: AbCompareRequest,
  signal?: AbortSignal,
): Promise<AbCompareReportResponse> {
  return post("/api/replay/ab-compare", payload, signal);
}

export function fetchUnifiedAuditEvents(
  query: UnifiedAuditQuery = {},
  actorRole?: RbacRole,
  signal?: AbortSignal,
): Promise<UnifiedAuditListResponse> {
  return get(withQuery("/api/audit/events", { ...query }), signal, roleHeaders(actorRole));
}
