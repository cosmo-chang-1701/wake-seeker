/** 後端統一錯誤格式（docs/SPEC.md §6） */
export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
  };
}

export type EventType = "dark_target" | "ais_gap" | "implausible_jump" | "station_degraded";
export type EventStatus = "pending" | "confirmed" | "false_positive" | "monitoring";
export type DispositionStatus = Exclude<EventStatus, "pending">;
export type OperatorRole = "duty_operator" | "data_engineer" | "system_admin";
export type ConfidenceLevel = "high" | "medium" | "low";

/** 清單回應；total 為套用 limit／offset 之前的筆數 */
export interface ItemList<T> {
  items: T[];
  total: number;
}

/** GET /api/vessels */
export interface Vessel {
  mmsi: string;
  ship_type: string;
  last_raw_id: string;
  batch_id: string;
  last_event_time: string;
  lat: number;
  lon: number;
  sog: number;
  cog: number;
}

export interface TrackPoint {
  raw_id: string;
  event_time: string;
  lat: number;
  lon: number;
  sog: number;
  cog: number;
  station_id: string;
  late_arrival: boolean;
  clock_offset_ms: number;
  is_gap: boolean | null;
  is_jump: boolean | null;
  /** true 時不可與前一點連線 */
  segment_break: boolean;
}

/** GET /api/vessels/{mmsi}/track */
export interface VesselTrack {
  mmsi: string;
  points: TrackPoint[];
  /** 查詢時間範圍內的總點數；大於 points 長度時，僅回傳其中最新的部分 */
  total: number;
}

export interface TrackQuery {
  from?: string;
  to?: string;
}

/** GET /api/detections（新到舊） */
export interface Detection {
  raw_id: string;
  detection_id: string;
  station_id: string;
  event_time: string;
  lat: number;
  lon: number;
  position_uncertainty_m: number;
  signal_strength_dbm: number;
  freq_mhz: number;
  fingerprint_id: string | null;
  late_arrival: boolean;
  clock_offset_ms: number;
  correlation_status: "matched" | "unmatched" | null;
  mmsi: string | null;
  confidence: number | null;
  confidence_level: ConfidenceLevel | null;
}

export interface DetectionQuery {
  from?: string;
  to?: string;
  correlation_status?: "matched" | "unmatched";
  limit?: number;
  offset?: number;
}

/** GET /api/events（新到舊） */
export interface EventSummary {
  event_id: string;
  batch_id: string;
  event_type: EventType;
  status: EventStatus;
  mmsi: string | null;
  /** 僅 station_degraded 事件有值 */
  station_id: string | null;
  started_at: string;
  ended_at: string;
  /** 感測站沒有位置資料時事件即無位置；lat 與 lon 同時為 null，不可以 0 代替 */
  lat: number | null;
  lon: number | null;
  position_uncertainty_m: number | null;
  confidence: number | null;
  detected_at: string;
  is_current: boolean;
}

export interface EventQuery {
  status?: EventStatus;
  type?: EventType;
  batch_id?: string;
  include_superseded?: boolean;
  limit?: number;
  offset?: number;
}

/** GET /api/events/{event_id} */
export interface EventDetail extends EventSummary {
  details: EventDetails;
  track_fragment: TrackFragmentPoint[];
  correlations: CorrelationEvidence[];
  /**
   * 事件的關聯紀錄總筆數；大於 correlations 長度時，僅回傳事件主體與最早的部分，
   * 其餘由 GET /api/events/{event_id}/correlations 分頁讀取
   */
  correlations_total: number;
  /** 新到舊 */
  dispositions: DispositionRecord[];
  /** 讀取時最近一次成功管線階段的序號；分頁回應的版本不同時不可併列 */
  data_version: number;
}

/** 事件明細的分頁回應；data_version 與明細的不同，代表兩次讀取之間執行過管線 */
export interface VersionedItemList<T> extends ItemList<T> {
  data_version: number;
}

export type DarkTargetLabel = "known_vessel" | "unknown_target" | "noise";

/** GET /api/events/{event_id}/evidence 的項目 */
export interface GapEvidence {
  raw_id: string;
  detection_id: string;
  basis: "fingerprint" | "nearby";
}

export type EventDetails =
  | {
      kind: "dark_target";
      signal_strength_dbm: number;
      threshold_dbm: number;
      gate_m: number;
      candidate_count: number;
      label: DarkTargetLabel;
      probabilities: Record<DarkTargetLabel, number>;
      model_name: string;
      model_version: string;
    }
  | {
      kind: "ais_gap";
      duration_s: number;
      threshold_s: number;
      evidence: GapEvidence[];
      /** 佐證總筆數；大於 evidence 長度時，僅回傳前段，其餘分頁讀取 */
      evidence_total: number;
    }
  | {
      kind: "implausible_jump";
      implied_speed_kn: number | null;
      speed_limit_kn: number;
      distance_m: number;
      elapsed_s: number;
      /** 僅同時刻跳變有值；一般跳變與欄位新增前儲存的事件為 null */
      same_time_tolerance_m: number | null;
    }
  | {
      kind: "station_degraded";
      duration_s: number;
      abnormal_heartbeats: number;
      offline_heartbeats: number;
      min_heartbeats: number;
      max_buffered_records: number;
      /** false 表示沒有觀測到恢復：可能是心跳中斷，也可能是資料到此為止 */
      recovered: boolean;
    };

export interface TrackFragmentPoint {
  raw_id: string;
  event_time: string;
  lat: number;
  lon: number;
  sog: number;
  cog: number;
  side: "before" | "after";
}

export type ScoreComponentName = "spatial" | "temporal" | "fingerprint" | "course";

export interface ScoreComponent {
  name: ScoreComponentName;
  value: number;
  weight: number;
}

export interface CorrelationEvidence {
  correlation_id: string;
  role: "subject" | "evidence";
  /**
   * station_heartbeat：anchor 為本批次首筆異常心跳；matched 為收尾心跳（恢復心跳，或最後一筆異常心跳），
   * null 表示收尾心跳即為 anchor；candidate_count 為整段異常期間的異常心跳數，
   * time_delta_ms 為兩筆心跳的時間差
   */
  kind: "rf_ais" | "ais_track" | "station_heartbeat";
  status: "matched" | "unmatched";
  mmsi: string | null;
  candidate_count: number;
  time_delta_ms: number | null;
  distance_m: number | null;
  gate_m: number | null;
  confidence: number | null;
  confidence_level: ConfidenceLevel | null;
  components: ScoreComponent[];
  fingerprint_mmsi: string | null;
  fingerprint_support: number;
  fingerprint_share: number | null;
  is_current: boolean;
  anchor: RecordTrace;
  matched: RecordTrace | null;
}

/** 回溯到 raw_messages 原文的關聯紀錄 */
export interface RecordTrace {
  raw_id: string;
  batch_id: string;
  source: MessageSource;
  content_hash: string;
  received_at: string;
  reported_time: string | null;
  event_time: string | null;
  clock_offset_ms: number;
  late_arrival: boolean;
  station_id: string | null;
  lat: number | null;
  lon: number | null;
  position_uncertainty_m: number | null;
  normalized_json: string;
  raw_payload: string;
}

/** POST /api/events/{event_id}/disposition 的請求 */
export interface DispositionRequest {
  status: DispositionStatus;
  expected_status: EventStatus;
  operator_role: OperatorRole;
  /** 最多 1000 字，可為空字串 */
  note: string;
}

export interface DispositionRecord {
  disposition_id: string;
  event_id: string;
  previous_status: EventStatus;
  new_status: DispositionStatus;
  operator_role: OperatorRole;
  note: string;
  disposed_at: string;
  /** 處置當下的事件證據（JSON 原文）；null 表示紀錄早於證據快照功能，或本回應未附上 */
  evidence_json: string | null;
  /**
   * true 表示快照仍保存在稽核紀錄中，只是明細回應僅附最新幾筆處置的快照；
   * 由 GET /api/events/{event_id}/dispositions/{disposition_id} 讀取
   */
  evidence_json_omitted: boolean;
  /** 與現行證據比對的結果；沒有快照或快照格式版本無法辨識時為 null */
  evidence_changed: boolean | null;
}

export interface DispositionResult {
  event: EventSummary;
  disposition: DispositionRecord;
}

export type MessageSource = "ais" | "rf" | "heartbeat";

/** 欄位涵蓋全部事件型別 */
export type EventCounts = Record<EventType, number>;

export interface TrendBucket {
  bucket_start: string;
  counts: EventCounts;
}

/** GET /api/dashboard/summary */
export interface DashboardSummary {
  synthetic: boolean;
  data_time: string | null;
  vessels_total: number;
  events_pending: number;
  stations: { total: number; healthy: number };
  /** 沒有任何訊息時 score 為 null */
  quality: { score: number | null; valid: number; quarantined: number };
  event_trend: TrendBucket[];
}

export type StationHealth = "healthy" | "degraded" | "offline";
export type ReportedStationStatus = "online" | "degraded" | "offline";

export interface StationItem {
  station_id: string;
  health: StationHealth;
  reported_status: ReportedStationStatus;
  is_stale: boolean;
  last_heartbeat_at: string;
  reported_clock_offset_ms: number;
  buffered_records: number;
  heartbeat_count: number;
}

/** GET /api/stations */
export interface StationList extends ItemList<StationItem> {
  /** 逾時判斷的基準：所有站點中最新的心跳時間 */
  reference_time: string | null;
}

/** GET /api/models */
export interface ModelItem {
  model_name: string;
  model_version: string;
  feature_version: string;
  is_active: boolean;
  inference_count: number;
  /** 此模型版本推論過的相異偵測筆數；重跑不會增加 */
  detection_count: number;
  /** 僅計每筆偵測的最新一次推論，加總等於 detection_count */
  label_counts: Record<DarkTargetLabel, number>;
  avg_duration_ms: number | null;
  max_duration_ms: number | null;
  first_inferred_at: string | null;
  last_inferred_at: string | null;
}

/** 依管線順序排列 */
export type StageName =
  | "landing"
  | "normalize"
  | "dedupe_validate"
  | "enrich_correlate"
  | "serve";
/** 可指定重跑的階段；落地由匯入端點負責 */
export type ProcessingStage = Exclude<StageName, "landing">;
export type StageState = "success" | "failed" | "stale" | "not_run";

export interface BatchStage {
  stage: StageName;
  state: StageState;
  /** 三個筆數僅在 state 為 not_run 時為 null：未執行與執行後為零筆必須可區分 */
  input_count: number | null;
  output_count: number | null;
  new_count: number | null;
  duration_ms: number | null;
  finished_at: string | null;
}

/** GET /api/batches */
export interface BatchItem {
  batch_id: string;
  source_name: string;
  message_count: number;
  landed_at: string;
  /** 固定五個階段，依管線順序 */
  stages: BatchStage[];
}

export interface BatchQuery {
  limit?: number;
  offset?: number;
}

export interface StageSummary {
  stage: StageName;
  input_count: number;
  output_count: number;
  new_count: number;
  duration_ms: number;
}

export interface StageRecord extends StageSummary {
  status: "success" | "failed";
  error: string | null;
  started_at: string;
  finished_at: string;
}

/** GET /api/pipeline/runs */
export interface RunRecord {
  run_id: string;
  batch_id: string;
  source_name: string | null;
  status: "success" | "failed";
  started_at: string;
  finished_at: string;
  duration_ms: number;
  stages: StageRecord[];
}

export interface PipelineRunQuery {
  batch_id?: string;
  limit?: number;
  offset?: number;
}

/** POST /api/pipeline/run */
export interface PipelineRunResponse {
  run_id: string;
  batch_id: string;
  stages: StageSummary[];
  /** 單階段重跑後，結果已過期的下游階段 */
  stale_stages: ProcessingStage[];
}

export interface SourceCounts {
  received: number;
  unique: number;
  duplicate: number;
  late_arrival: number;
  missing_value: number;
  quarantined: number;
  time_corrected: number;
  format_normalized: number;
  valid: number;
  balanced: boolean;
}

export type ReconciliationStatus = "matched" | "mismatched" | "no_ground_truth";

export interface ReconciliationItem {
  source: string;
  metric: string;
  expected: number;
  actual: number;
  difference: number;
  matched: boolean;
  missing_samples: string[];
  unexpected_samples: string[];
}

export interface ReconciliationEvent {
  injection: EventType;
  injected: number;
  detected: number | null;
  difference: number | null;
}

export interface Reconciliation {
  status: ReconciliationStatus;
  seed: number | null;
  items: ReconciliationItem[];
  /** 依對帳檔列出；較舊的對帳檔缺少部分事件型別，不可假設每一型都有一列 */
  events: ReconciliationEvent[];
  unreadable_files: string[];
}

export type QualityCorrelation =
  | {
      status: "available";
      /** 沒有可評估的偵測時為 null */
      success_rate: number | null;
      evaluated: number;
      matched: number;
      unmatched: number;
      levels: Record<ConfidenceLevel, number>;
      /** 後端由事件表計數，涵蓋全部事件型別（沒有事件者為 0） */
      events: Record<EventType, number>;
      reason: null;
    }
  | { status: "not_available"; success_rate: null; reason: string };

export type AisMode = "synthetic" | "live";

export type AisCoverageType =
  | "official_live"
  | "volunteer_live"
  | "historical"
  | "density"
  | "synthetic";

/** GET /api/ais-sources/status 的單一來源項目 */
export interface AisSourceCatalogItem {
  source_name: string;
  coverage_type: AisCoverageType;
  implemented: boolean;
  configured: boolean;
  requires_credentials: boolean;
  license_name: string;
  attribution: string;
  limitations: string;
}

/** GET /api/ais-sources/status */
export interface AisSourcesStatusResponse {
  mode: AisMode;
  is_synthetic: boolean;
  region_id: string;
  region_label: string;
  merge_mode: boolean;
  rf_available: boolean;
  available_event_types: EventType[];
  unavailable_event_types: EventType[];
  unavailable_notice: string | null;
  sources: AisSourceCatalogItem[];
}

export interface CoverageCellItem {
  cell_id: string;
  min_lat: number;
  max_lat: number;
  min_lon: number;
  max_lon: number;
  has_coverage: boolean;
  best_source_type: AisCoverageType | null;
  candidate_sources: string[];
}

/** GET /api/ais-sources/coverage */
export interface AisCoverageResponse {
  step_deg: number;
  total_cells: number;
  covered_cells: number;
  uncovered_cells: number;
  cells: CoverageCellItem[];
}

export interface RegionItem {
  region_id: string;
  label: string;
  min_lat: number;
  min_lon: number;
  max_lat: number;
  max_lon: number;
  description: string;
}

/** GET /api/ais-sources/regions */
export interface AisRegionsResponse {
  items: RegionItem[];
  total: number;
}

export interface SwitchAuditItem {
  timestamp: string;
  region_key: string;
  previous_source: string | null;
  new_source: string | null;
  reason: string;
  consecutive_recovery_hits: number;
  total_records: number | null;
  live_count: number | null;
  stale_count: number | null;
  expired_count: number | null;
  fresh_ratio: number | null;
  http_status: number | null;
  failure_reasons: string[];
}

export type AisModeAuditAction = "mode_changed" | "permission_denied";

export interface AisModeAuditItem {
  audit_id: string;
  action: AisModeAuditAction;
  actor: string;
  actor_role: string;
  previous_mode: AisMode | null;
  new_mode: AisMode;
  reason: string;
  created_at: string;
}

/** GET /api/ais-sources/audit */
export interface AisAuditResponse {
  items: SwitchAuditItem[];
  total: number;
  mode_audit?: AisModeAuditItem[];
}

/** POST /api/ais-sources/mode 的請求 */
export interface AisModeUpdateRequest {
  mode: AisMode;
  actor?: string;
  reason?: string;
}

/** POST /api/ais-sources/mode 的回應 */
export interface AisModeUpdateResponse {
  mode: AisMode;
  is_synthetic: boolean;
  previous_mode: AisMode | null;
  updated_by: string;
  updated_role: string;
  reason: string;
  updated_at: string;
  rf_available: boolean;
  available_event_types: EventType[];
  unavailable_event_types: EventType[];
  unavailable_notice: string | null;
}

/** GET /api/quality/report */
export interface QualityReport {
  batch_id: string;
  content_sha256: string;
  synthetic: boolean;
  data_mode: AisMode;
  rf_available: boolean;
  unavailable_event_types: EventType[];
  stale_count: number;
  expired_count: number;
  sources: Record<MessageSource, SourceCounts>;
  total: SourceCounts;
  correlation: QualityCorrelation;
  reconciliation: Reconciliation;
}

export interface QuarantineReason {
  reason: string;
  /** 沒有單一欄位可指時為空字串 */
  field: string;
}

/** GET /api/quarantine */
export interface QuarantineItem {
  raw_id: string;
  batch_id: string;
  source: MessageSource;
  received_at: string;
  quarantined_at: string;
  reasons: QuarantineReason[];
  raw_payload: string;
}

export interface QuarantineQuery {
  batch_id?: string;
  limit?: number;
  offset?: number;
}

export interface EvaluationScore {
  event_type: EventType;
  tp: number;
  fp: number;
  fn: number;
  precision: number | null;
  recall: number | null;
  passed: boolean;
}

/** GET /api/evaluation/report */
export interface EvaluationReport {
  synthetic: boolean;
  batch_id: string;
  status: "available" | "no_ground_truth";
  seed: number | null;
  thresholds: { min_precision: number; min_recall: number; gap_min_iou: number };
  scores: EvaluationScore[];
  dark_targets_injected: number | null;
  dark_targets_found: number | null;
  untraceable_events: number | null;
  unreadable_files: string[];
}

export type TrackStatus = "tentative" | "confirmed" | "coasting" | "closed";

export type LineageEventKind =
  | "create"
  | "status_change"
  | "merge"
  | "split"
  | "close"
  | "revert"
  | "association_decision";

export type AssociationStatus = "suggested" | "confirmed" | "rejected";
export type AssociationDecision = "confirmed" | "rejected";
export type AssetType = "sensor_station" | "uav" | "patrol_vessel" | "shore_station";
export type AssetAvailability = "available" | "busy" | "maintenance" | "offline";
export type TimelineEntryKind = "detection" | "lineage" | "association" | "event";

export interface UncertaintyEllipse {
  semi_major_m: number;
  semi_minor_m: number;
  bearing_deg: number;
}

export interface OntologySyncRequest {
  batch_id: string;
  reference_now?: string | null;
  actor?: string;
}

export interface OntologySyncResponse {
  batch_id: string;
  emitters_created: number;
  stations_upserted: number;
  detections_created: number;
  tracks_created: number;
  tracks_updated: number;
  associations_created: number;
  events_linked: number;
  schema_version: number;
}

export interface TrackSummary {
  track_id: string;
  status: TrackStatus;
  vessel_mmsi: string | null;
  emitter_id: string | null;
  last_lat: number;
  last_lon: number;
  last_sog: number | null;
  last_cog: number | null;
  last_position_at: string;
  last_position_at_ms: number;
  last_source: string;
  last_station: string | null;
  last_age_s: number | null;
  uncertainty_ellipse: UncertaintyEllipse;
  confidence: number;
  created_by: string;
  created_at: string;
  updated_at: string;
  reason: string;
  merged_into_track_id: string | null;
  schema_version: number;
  detection_count: number;
}

export interface OntologyDetection {
  detection_id: string;
  raw_id: string;
  source: string;
  station: string | null;
  position_at: string;
  position_at_ms: number;
  received_at: string;
  age_s: number | null;
  lat: number;
  lon: number;
  sog: number | null;
  cog: number | null;
  confidence: number | null;
  original_track_id: string | null;
  current_track_id: string | null;
  emitter_id: string | null;
  mmsi: string | null;
  created_at: string;
  schema_version: number;
}

export interface LinkedEvent {
  event_id: string;
  event_type: string;
  status: string;
  started_at: string;
  ended_at: string;
  lat: number | null;
  lon: number | null;
  confidence: number | null;
  is_current: boolean;
}

export interface LineageTrackSnapshotItem {
  track_id: string;
  status?: string | null;
  merged_into_track_id?: string | null;
  updated_at?: string | null;
  snapshot_json: string;
}

export interface LineageDetectionLinkItem {
  detection_id: string;
  track_id: string;
}

export interface LineageAssociationSnapshotItem {
  association_id: string;
  status?: string | null;
  snapshot_json: string;
}

export interface LineageSnapshot {
  tracks: LineageTrackSnapshotItem[];
  detections: LineageDetectionLinkItem[];
  associations: LineageAssociationSnapshotItem[];
}

export interface LineageEvent {
  lineage_id: string;
  event_kind: LineageEventKind;
  primary_track_id: string;
  secondary_track_id: string | null;
  detection_ids: string[];
  previous_snapshot: LineageSnapshot;
  new_snapshot: LineageSnapshot;
  reverted_lineage_id: string | null;
  actor: string;
  reason: string;
  confidence: number | null;
  created_at: string;
  schema_version: number;
}

export interface AssociationEvidence {
  batch_id?: string | null;
  detection_id?: string | null;
  raw_id?: string | null;
  correlation_id?: string | null;
  source?: string | null;
  station?: string | null;
  position_at?: string | null;
  age_s?: number | null;
}

export interface TrackAssociation {
  association_id: string;
  track_id: string;
  vessel_mmsi: string | null;
  emitter_id: string | null;
  status: AssociationStatus;
  confidence: number;
  reason: string;
  evidence: AssociationEvidence;
  proposed_by: string;
  proposed_at: string;
  decided_by: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  schema_version: number;
}

export interface TimelineEntryDetails {
  raw_id?: string | null;
  original_track_id?: string | null;
  current_track_id?: string | null;
  mmsi?: string | null;
  emitter_id?: string | null;
  event_kind?: string | null;
  primary_track_id?: string | null;
  secondary_track_id?: string | null;
  detection_count?: number | null;
  reverted_lineage_id?: string | null;
  status?: string | null;
  reason?: string | null;
  decision_reason?: string | null;
  event_type?: string | null;
  ended_at?: string | null;
  is_current?: boolean | null;
  confidence?: number | null;
}

export interface TimelineEntry {
  entry_kind: TimelineEntryKind;
  timestamp: string;
  summary: string;
  source: string | null;
  station: string | null;
  position_at: string | null;
  age_s: number | null;
  actor: string | null;
  reference_id: string;
  details: TimelineEntryDetails;
}

export interface TrackDetail {
  track: TrackSummary;
  uncertainty_ellipse: UncertaintyEllipse;
  detections: OntologyDetection[];
  events: LinkedEvent[];
  associations: TrackAssociation[];
  lineage: LineageEvent[];
}

export interface TrackTimelineResponse {
  track_id: string;
  items: TimelineEntry[];
  total: number;
}

export interface OntologyTracksQuery {
  status?: TrackStatus | null;
  include_closed?: boolean;
  limit?: number;
  offset?: number;
}

export interface OntologyAssociationsQuery {
  status?: AssociationStatus | null;
  track_id?: string | null;
  limit?: number;
  offset?: number;
}

export interface OntologyPageQuery {
  limit?: number;
  offset?: number;
}

export interface TrackStatusRequest {
  new_status: TrackStatus;
  actor: string;
  reason: string;
  confidence?: number | null;
}

export interface TrackStatusChangeResponse {
  track: TrackSummary;
  lineage: LineageEvent;
}

export interface TrackMergeRequest {
  primary_track_id: string;
  secondary_track_id: string;
  actor: string;
  reason: string;
  confidence?: number | null;
}

export interface TrackMergeResponse {
  primary_track: TrackSummary;
  secondary_track: TrackSummary;
  lineage: LineageEvent;
}

export interface TrackSplitRequest {
  detection_ids: string[];
  actor: string;
  reason: string;
  confidence?: number | null;
}

export interface TrackSplitResponse {
  source_track: TrackSummary;
  new_track: TrackSummary;
  lineage: LineageEvent;
}

export interface LineageRevertRequest {
  actor: string;
  reason: string;
}

export interface AssociationDecisionRequest {
  decision: AssociationDecision;
  actor: string;
  reason: string;
}

export interface EmitterItem {
  emitter_id: string;
  fingerprint_id: string;
  freq_band_mhz: string | null;
  feature_version: string;
  schema_version: number;
  created_at: string;
  created_by: string;
}

export interface AssetItem {
  asset_id: string;
  name: string;
  asset_type: AssetType;
  availability: AssetAvailability;
  lat: number | null;
  lon: number | null;
  synthetic_cost: number;
  is_synthetic: boolean;
  updated_at: string;
  schema_version: number;
}

// ── M6 融合特徵、預測、異常偵測與風險評估 ──────────────────────────

export type FeatureGroup =
  | "ais_behavior"
  | "rf_signal"
  | "station_health"
  | "spatiotemporal"
  | "freshness_provenance";
export type FeatureMode = "full" | "ais_only";
export type DataMode = "synthetic" | "live";
export type SplitMode = "by_vessel" | "by_time";
export type RiskLevel = "low" | "medium" | "high";
export type ErrorType = "false_positive" | "false_negative";

export interface FeatureDefinition {
  name: string;
  group: FeatureGroup;
  description: string;
  unit: string;
  missing_strategy: string;
  leakage_risk: string;
  ais_only_eligible: boolean;
}

/** GET /api/fusion/feature-dictionary */
export interface FeatureDictionaryResponse {
  feature_version: string;
  full_feature_names: string[];
  ais_only_feature_names: string[];
  rf_feature_names: string[];
  features: FeatureDefinition[];
}

/** POST /api/fusion/evaluate */
export interface EvaluateRequest {
  split_mode?: SplitMode;
  mode?: FeatureMode;
  seed?: number;
  sample_count?: number;
  test_fraction?: number;
  fp_cost?: number;
  fn_cost?: number;
  l2_lambda?: number;
  learning_rate?: number;
  epochs?: number;
}

export interface ConfusionMatrix {
  tp: number;
  fp: number;
  fn: number;
  tn: number;
  total: number;
  precision: number;
  recall: number;
  f1: number;
  accuracy: number;
}

export interface ModelContract {
  model_name: string;
  model_version: string;
  feature_version: string;
  mode: FeatureMode;
  feature_names: string[];
  means: number[];
  stds: number[];
  weights: number[];
  bias: number;
  threshold: number;
  data_mode: DataMode;
}

export interface FailureCase {
  sample_id: string;
  mmsi: string;
  error_type: ErrorType;
  actual_label: number;
  predicted_label: number;
  probability: number;
  scenario_tag: string;
}

export interface ModelEvaluation {
  contract: ModelContract;
  confusion: ConfusionMatrix;
  failure_cases: FailureCase[];
  sample_count: number;
}

export interface ComparisonReportResponse {
  dataset_is_synthetic: boolean;
  split_mode: SplitMode;
  mode: FeatureMode;
  seed: number;
  train_size: number;
  test_size: number;
  fp_cost: number;
  fn_cost: number;
  threshold: number;
  logistic: ModelEvaluation;
  rule_baseline: ModelEvaluation;
  limitations: string[];
}

/** POST /api/fusion/predict-track */
export interface PredictTrackRequest {
  lat: number;
  lon: number;
  sog_kn: number;
  cog_deg: number;
  position_at: string;
  source: string;
  station?: string | null;
  age_s?: number | null;
  uncertainty_m?: number;
  track_id?: string | null;
  mmsi?: string | null;
  horizons_s?: number[];
  speed_sigma_kn?: number;
  drift_sigma_m_per_min?: number;
  now?: string | null;
  coasting_threshold_s?: number;
  persist?: boolean;
}

export interface PredictionPoint {
  horizon_s: number;
  predicted_lat: number;
  predicted_lon: number;
  semi_major_m: number;
  semi_minor_m: number;
  bearing_deg: number;
}

export interface CoastingAssessment {
  is_coasting: boolean;
  gap_s: number;
  coasting_threshold_s: number;
  projected_lat: number;
  projected_lon: number;
  uncertainty_radius_m: number;
  reacquisition_recommendations: string[];
}

export interface PredictTrackResponse {
  source: string;
  station: string | null;
  position_at: string;
  age_s: number | null;
  track_id: string | null;
  mmsi: string | null;
  predictions: PredictionPoint[];
  coasting: CoastingAssessment | null;
  persisted_prediction_ids: string[];
}

export interface FusionFeatureValues {
  sog_kn?: number | null;
  speed_delta_kn?: number | null;
  course_change_deg?: number | null;
  dwell_minutes?: number | null;
  distance_to_shore_km?: number | null;
  rf_signal_dbm?: number | null;
  rf_detection_count?: number | null;
  rf_uncertainty_m?: number | null;
  rf_fingerprint_similarity?: number | null;
  station_health_score?: number | null;
  ais_gap_minutes?: number | null;
  hour_sin?: number | null;
  hour_cos?: number | null;
  position_age_s?: number | null;
  is_official_source?: number | null;
  rf_missing?: number | null;
}

/** POST /api/fusion/analyze-risk */
export interface AnalyzeRiskRequest {
  features: FusionFeatureValues;
  rf_available: boolean;
  data_mode: DataMode;
  source: string;
  station?: string | null;
  position_at: string;
  age_s?: number | null;
  track_id?: string | null;
  mmsi?: string | null;
  fp_cost?: number;
  fn_cost?: number;
  high_margin?: number;
  persist?: boolean;
}

export interface ContributingFactor {
  factor: string;
  value: number | null;
  weight: number;
  contribution: number;
  note: string;
}

export interface RiskAssessmentResponse {
  risk_score: number;
  risk_level: RiskLevel;
  threshold_used: number;
  confidence: number;
  contributing_factors: ContributingFactor[];
  model_name: string;
  model_version: string;
  feature_version: string;
  mode: FeatureMode;
  data_mode: DataMode;
  rf_available: boolean;
  rf_missing: number;
  source: string;
  station: string | null;
  position_at: string;
  age_s: number | null;
  performance_claim_allowed: boolean;
  disclaimer: string;
  input_hash: string;
  inference_id: string | null;
  feature_record_id: string | null;
}

/** GET /api/fusion/inferences */
export interface InferenceRecord {
  inference_id: string;
  model_name: string;
  model_version: string;
  feature_version: string;
  mode: FeatureMode;
  data_mode: DataMode;
  rf_available: boolean;
  source: string;
  station: string | null;
  position_at: string;
  age_s: number | null;
  input_hash: string;
  risk_score: number;
  risk_level: RiskLevel;
  threshold_used: number;
  confidence: number;
  performance_claim_allowed: boolean;
  disclaimer: string;
  contributing_factors: ContributingFactor[];
  inferred_at: string;
}

export interface InferencesQuery {
  limit?: number;
  offset?: number;
}

// ── M7 輕量 RBAC、決策工作流狀態機與民用行動方案（COA） ─────────────

export type RbacRole = "viewer" | "operator" | "approver" | "admin";
export type ApprovalLevel = "low" | "medium" | "high";
export type WorkflowPermission =
  | "workflow:read"
  | "workflow:triage"
  | "workflow:assign"
  | "workflow:monitor"
  | "workflow:resolve"
  | "workflow:dismiss"
  | "workflow:escalate"
  | "coa:propose"
  | "coa:approve_low"
  | "coa:approve_medium"
  | "coa:approve_high"
  | "task:execute"
  | "audit:read";

export type WorkflowStatus =
  | "new"
  | "triaged"
  | "assigned"
  | "monitoring"
  | "resolved"
  | "dismissed";
export type WorkflowTransitionTarget = Exclude<WorkflowStatus, "new">;
export type WorkflowSeverity = "low" | "medium" | "high";
export type DismissalReasonCode =
  | "false_alarm"
  | "known_traffic"
  | "sensor_artifact"
  | "duplicate_event"
  | "other";
export type TaskExecutionStatus =
  | "draft"
  | "approved"
  | "in_progress"
  | "completed"
  | "cancelled";
export type ActionType =
  | "increase_sampling"
  | "dispatch_uav"
  | "notify_patrol_vessel"
  | "contact_port"
  | "continue_monitoring";
export type PlanStatus = "proposed" | "approved" | "rejected";
export type AuditAction =
  | "case_created"
  | "status_transition"
  | "sla_escalated"
  | "plan_proposed"
  | "plan_approved"
  | "plan_rejected"
  | "task_execution_updated"
  | "permission_denied";

export interface RolePermissions {
  role: RbacRole;
  permissions: WorkflowPermission[];
}

/** GET /api/workflow/rbac/matrix */
export interface RbacMatrixResponse {
  roles: RolePermissions[];
  all_permissions: WorkflowPermission[];
}

export interface CoaWeightsInput {
  coverage_weight?: number;
  speed_weight?: number;
  cost_weight?: number;
  risk_weight?: number;
}

export interface CoaWeights {
  coverage_weight: number;
  speed_weight: number;
  cost_weight: number;
  risk_weight: number;
}

export interface PlanFactor {
  name: string;
  raw_value: number;
  normalized_value: number;
  weight: number;
  contribution: number;
  note: string;
}

/** POST /api/workflow/cases */
export interface CreateWorkflowCaseRequest {
  title: string;
  severity: WorkflowSeverity;
  source: string;
  actor: string;
  event_id?: string | null;
  track_id?: string | null;
  assignee?: string | null;
  lat?: number | null;
  lon?: number | null;
  station?: string | null;
  position_at?: string | null;
  age_s?: number | null;
  sla_due_at?: string | null;
}

export interface WorkflowCase {
  case_id: string;
  event_id: string | null;
  track_id: string | null;
  title: string;
  severity: WorkflowSeverity;
  status: WorkflowStatus;
  assignee: string | null;
  dismissal_reason_code: DismissalReasonCode | null;
  lat: number | null;
  lon: number | null;
  source: string;
  station: string | null;
  position_at: string | null;
  age_s: number | null;
  sla_due_at: string;
  sla_due_at_ms: number;
  sla_overdue: boolean;
  escalated: boolean;
  escalated_at: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface WorkflowCasesQuery {
  status?: WorkflowStatus | null;
  severity?: WorkflowSeverity | null;
  escalated_only?: boolean;
  limit?: number;
  offset?: number;
}

/** POST /api/workflow/cases/{case_id}/transition */
export interface TransitionCaseRequest {
  target_status: WorkflowTransitionTarget;
  actor: string;
  reason: string;
  expected_status?: WorkflowStatus | null;
  assignee?: string | null;
  dismissal_reason_code?: DismissalReasonCode | null;
}

/** POST /api/workflow/cases/escalate-sla */
export interface EscalateSlaRequest {
  actor: string;
  reason?: string;
  now?: string | null;
}

export interface EscalateSlaResponse {
  escalated_count: number;
  cases: WorkflowCase[];
}

/** POST /api/workflow/cases/{case_id}/plans/recommend */
export interface RecommendPlansRequest {
  actor: string;
  weights?: CoaWeightsInput;
}

export interface ActionPlan {
  plan_id: string;
  case_id: string;
  action_type: ActionType;
  label: string;
  time_to_effect_min: number;
  coverage_gain: number;
  synthetic_cost: number;
  risk_score: number;
  total_score: number;
  approval_level: ApprovalLevel;
  status: PlanStatus;
  weights: CoaWeights;
  factors: PlanFactor[];
  is_synthetic: boolean;
  proposed_by: string;
  proposed_at: string;
  decided_by: string | null;
  decided_role: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  task_id: string | null;
}

export interface RecommendPlansResponse {
  case_id: string;
  plans: ActionPlan[];
}

/** POST /api/workflow/plans/{plan_id}/approve */
export interface ApprovePlanRequest {
  actor: string;
  reason: string;
  assignee?: string | null;
}

/** POST /api/workflow/plans/{plan_id}/reject */
export interface RejectPlanRequest {
  actor: string;
  reason: string;
}

export interface TaskApprovalRecord {
  case_id?: string | null;
  plan_id?: string | null;
  action_type?: string | null;
  approval_level?: string | null;
  decided_by?: string | null;
  decided_role?: string | null;
  decided_at?: string | null;
  decision_reason?: string | null;
}

export interface WorkflowTask {
  task_id: string;
  event_id: string | null;
  asset_id: string | null;
  assignee: string | null;
  status: TaskExecutionStatus;
  approval_record: TaskApprovalRecord | null;
  created_by: string;
  created_at: string;
  updated_at: string;
  reason: string;
  schema_version: number;
}

export interface ApprovePlanResponse {
  plan: ActionPlan;
  task: WorkflowTask;
}

/** POST /api/workflow/tasks/{task_id}/execution */
export interface UpdateTaskExecutionRequest {
  status: TaskExecutionStatus;
  actor: string;
  result_summary: string;
  assignee?: string | null;
}

export interface WorkflowAuditDetails {
  operation?: string | null;
  raw_role?: string | null;
  required_permission?: string | null;
  severity?: string | null;
  sla_due_at?: string | null;
  assignee?: string | null;
  dismissal_reason_code?: string | null;
  action_type?: string | null;
  approval_level?: string | null;
  total_score?: number | null;
  execution_status?: string | null;
  result_summary?: string | null;
}

export interface WorkflowAuditEntry {
  audit_id: string;
  case_id: string | null;
  plan_id: string | null;
  task_id: string | null;
  action: AuditAction;
  actor: string;
  actor_role: string;
  previous_status: string | null;
  new_status: string | null;
  reason: string;
  details: WorkflowAuditDetails;
  created_at: string;
}

export interface WorkflowAuditQuery {
  case_id?: string | null;
  action?: AuditAction | null;
  limit?: number;
  offset?: number;
}

/** GET /api/workflow/cases/{case_id} */
export interface WorkflowCaseDetailResponse {
  case: WorkflowCase;
  plans: ActionPlan[];
  tasks: WorkflowTask[];
  audit: WorkflowAuditEntry[];
}

// ── M8 情境重播、分層評估、A/B 比較與統一 RBAC 稽核遮罩 ─────────────

export type SourceLayer = "official_live" | "volunteer_live" | "synthetic" | "historical";
export type FreshnessLayer = "live" | "stale" | "expired";
export type StepKind = "detection" | "fusion" | "event" | "disposition" | "action_plan" | "closure";
export type AbKind = "rule_vs_ml" | "threshold" | "coa_weights";
export type MaskingLevel = "strict" | "partial" | "operational" | "full";
export type AuditTableFilter =
  | "all"
  | "workflow_audit_log"
  | "event_dispositions"
  | "track_lineage_events"
  | "fusion_inference_records"
  | "ais_mode_audit_log";

export interface CoaWeightsReplayInput {
  coverage_weight?: number;
  speed_weight?: number;
  cost_weight?: number;
  risk_weight?: number;
}

/** POST /api/replay/run */
export interface ReplayRunRequest {
  seed?: number;
  sample_count?: number;
  fp_cost?: number;
  fn_cost?: number;
  use_ml?: boolean;
  coa_weights?: CoaWeightsReplayInput | null;
}

export interface ReplayThresholdsResponse {
  fp_cost: number;
  fn_cost: number;
  risk_threshold: number;
}

export interface LayeredMetricsResponse {
  layer_key: string;
  sample_count: number;
  tp: number;
  fp: number;
  fn: number;
  tn: number;
  precision: number;
  recall: number;
  f1: number;
  mean_detection_latency_s: number | null;
  mean_human_confirm_time_s: number | null;
  coa_adoption_rate: number | null;
  mean_closure_time_s: number | null;
  performance_claim_allowed: boolean;
}

export interface ReplayStepResponse {
  seq: number;
  step_kind: StepKind;
  timestamp: string;
  source: string;
  station: string | null;
  position_at: string;
  age_s: number | null;
  source_layer: SourceLayer;
  freshness_layer: FreshnessLayer;
  summary: string;
}

export interface ReplayReportResponse {
  seed: number;
  is_synthetic: boolean;
  source: string;
  model_name: string;
  model_version: string;
  feature_version: string;
  thresholds: ReplayThresholdsResponse;
  total_steps: number;
  steps: ReplayStepResponse[];
  overall_metrics: LayeredMetricsResponse;
  by_source: LayeredMetricsResponse[];
  by_freshness: LayeredMetricsResponse[];
  limitations: string[];
  report_markdown: string;
  report_hash: string;
}

/** POST /api/replay/ab-compare */
export interface AbCompareRequest {
  seed?: number;
  sample_count?: number;
  threshold_a?: number;
  threshold_b?: number;
  coa_weights_a?: CoaWeightsReplayInput | null;
  coa_weights_b?: CoaWeightsReplayInput | null;
}

export interface AbVariantResultResponse {
  variant_name: string;
  kind: AbKind;
  precision: number;
  recall: number;
  f1: number;
  fp: number;
  fn: number;
  coa_adoption_rate: number | null;
  top_action_type: string;
  mean_closure_time_s: number | null;
  report_hash: string;
}

export interface AbCompareReportResponse {
  seed: number;
  is_synthetic: boolean;
  sample_count: number;
  test_size: number;
  variants: AbVariantResultResponse[];
  winner_by_f1: string;
  summary: string;
}

export interface UnifiedAuditEventResponse {
  audit_key: string;
  table_name: string;
  record_id: string;
  action: string;
  actor: string;
  actor_role: string | null;
  note_or_reason: string;
  reference_id: string | null;
  timestamp: string;
  masking_level: MaskingLevel;
}

/** GET /api/audit/events */
export interface UnifiedAuditListResponse {
  items: UnifiedAuditEventResponse[];
  total: number;
  effective_role: RbacRole;
  masking_level: MaskingLevel;
}

export interface UnifiedAuditQuery {
  limit?: number;
  offset?: number;
  table_filter?: AuditTableFilter;
}
