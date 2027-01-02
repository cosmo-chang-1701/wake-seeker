// 此檔案由 apps/web/scripts/generate-api-types.mjs 依 apps/api/openapi.json 自動產生。
// 請勿手動編輯；後端 schema 變更後請執行 npm --prefix apps/web run generate:api。

export interface ApiSchemas {
  AisAuditResponse: {
    items: Array<ApiSchemas["SwitchAuditItem"]>;
    total: number;
  };
  AisCoverageResponse: {
    cells: Array<ApiSchemas["CoverageCellItem"]>;
    covered_cells: number;
    step_deg: number;
    total_cells: number;
    uncovered_cells: number;
  };
  AisGapDetails: {
    duration_s: number;
    evidence: Array<ApiSchemas["GapEvidence"]>;
    evidence_total: number;
    kind: "ais_gap";
    threshold_s: number;
  };
  AisRegionsResponse: {
    items: Array<ApiSchemas["RegionItem"]>;
    total: number;
  };
  AisSourcesStatusResponse: {
    available_event_types: Array<"dark_target" | "ais_gap" | "implausible_jump" | "station_degraded">;
    is_synthetic: boolean;
    merge_mode: boolean;
    mode: "synthetic" | "live";
    region_id: string;
    region_label: string;
    rf_available: boolean;
    sources: Array<ApiSchemas["SourceCatalogItem"]>;
    unavailable_event_types: Array<"dark_target" | "ais_gap" | "implausible_jump" | "station_degraded">;
    unavailable_notice: string | null;
  };
  AvailableCorrelation: {
    evaluated: number;
    events: Record<"dark_target" | "ais_gap" | "implausible_jump" | "station_degraded", number>;
    levels: ApiSchemas["ConfidenceCounts"];
    matched: number;
    reason: null;
    status: "available";
    success_rate: number | null;
    unmatched: number;
  };
  BatchItem: {
    batch_id: string;
    landed_at: string;
    message_count: number;
    source_name: string;
    stages: Array<ApiSchemas["BatchStage"]>;
  };
  BatchStage: {
    duration_ms: number | null;
    finished_at: string | null;
    input_count: number | null;
    new_count: number | null;
    output_count: number | null;
    stage: "landing" | "normalize" | "dedupe_validate" | "enrich_correlate" | "serve";
    state: "success" | "failed" | "stale" | "not_run";
  };
  ConfidenceCounts: {
    high: number;
    low: number;
    medium: number;
  };
  CorrelationEvidence: {
    anchor: ApiSchemas["RecordTrace"];
    candidate_count: number;
    components: Array<ApiSchemas["ScoreComponent"]>;
    confidence: number | null;
    confidence_level: "high" | "medium" | "low" | null;
    correlation_id: string;
    distance_m: number | null;
    fingerprint_mmsi: string | null;
    fingerprint_share: number | null;
    fingerprint_support: number;
    gate_m: number | null;
    is_current: boolean;
    kind: "rf_ais" | "ais_track" | "station_heartbeat";
    matched: ApiSchemas["RecordTrace"] | null;
    mmsi: string | null;
    role: "subject" | "evidence";
    status: "matched" | "unmatched";
    time_delta_ms: number | null;
  };
  CoverageCellItem: {
    best_source_type: "official_live" | "volunteer_live" | "historical" | "density" | "synthetic" | null;
    candidate_sources: Array<string>;
    cell_id: string;
    has_coverage: boolean;
    max_lat: number;
    max_lon: number;
    min_lat: number;
    min_lon: number;
  };
  DarkTargetDetails: {
    candidate_count: number;
    gate_m: number;
    kind: "dark_target";
    label: "known_vessel" | "unknown_target" | "noise";
    model_name: string;
    model_version: string;
    probabilities: Record<"known_vessel" | "unknown_target" | "noise", number>;
    signal_strength_dbm: number;
    threshold_dbm: number;
  };
  DashboardSummary: {
    data_time: string | null;
    event_trend: Array<ApiSchemas["TrendBucket"]>;
    events_pending: number;
    quality: ApiSchemas["QualityScore"];
    stations: ApiSchemas["StationTotals"];
    synthetic: boolean;
    vessels_total: number;
  };
  Detection: {
    clock_offset_ms: number;
    confidence: number | null;
    confidence_level: "high" | "medium" | "low" | null;
    correlation_status: "matched" | "unmatched" | null;
    detection_id: string;
    event_time: string;
    fingerprint_id: string | null;
    freq_mhz: number;
    lat: number;
    late_arrival: boolean;
    lon: number;
    mmsi: string | null;
    position_uncertainty_m: number;
    raw_id: string;
    signal_strength_dbm: number;
    station_id: string;
  };
  DispositionRecord: {
    disposed_at: string;
    disposition_id: string;
    event_id: string;
    evidence_changed: boolean | null;
    evidence_json: string | null;
    evidence_json_omitted: boolean;
    new_status: "confirmed" | "false_positive" | "monitoring";
    note: string;
    operator_role: "duty_operator" | "data_engineer" | "system_admin";
    previous_status: "pending" | "confirmed" | "false_positive" | "monitoring";
  };
  DispositionRequest: {
    expected_status: "pending" | "confirmed" | "false_positive" | "monitoring";
    note?: string;
    operator_role: "duty_operator" | "data_engineer" | "system_admin";
    status: "confirmed" | "false_positive" | "monitoring";
  };
  DispositionResult: {
    disposition: ApiSchemas["DispositionRecord"];
    event: ApiSchemas["EventSummary"];
  };
  ErrorBody: {
    error: ApiSchemas["ErrorDetail"];
  };
  ErrorDetail: {
    code: string;
    message: string;
  };
  EvaluationReport: {
    batch_id: string;
    dark_targets_found: number | null;
    dark_targets_injected: number | null;
    scores: Array<ApiSchemas["EventScore"]>;
    seed: number | null;
    status: "available" | "no_ground_truth";
    synthetic: boolean;
    thresholds: ApiSchemas["EvaluationThresholds"];
    unreadable_files: Array<string>;
    untraceable_events: number | null;
  };
  EvaluationThresholds: {
    gap_min_iou: number;
    min_precision: number;
    min_recall: number;
  };
  EventCounts: {
    ais_gap: number;
    dark_target: number;
    implausible_jump: number;
    station_degraded: number;
  };
  EventDetail: {
    batch_id: string;
    confidence: number | null;
    correlations: Array<ApiSchemas["CorrelationEvidence"]>;
    correlations_total: number;
    data_version: number;
    details: ApiSchemas["DarkTargetDetails"] | ApiSchemas["AisGapDetails"] | ApiSchemas["ImplausibleJumpDetails"] | ApiSchemas["StationDegradedDetails"];
    detected_at: string;
    dispositions: Array<ApiSchemas["DispositionRecord"]>;
    ended_at: string;
    event_id: string;
    event_type: "dark_target" | "ais_gap" | "implausible_jump" | "station_degraded";
    is_current: boolean;
    lat: number | null;
    lon: number | null;
    mmsi: string | null;
    position_uncertainty_m: number | null;
    started_at: string;
    station_id: string | null;
    status: "pending" | "confirmed" | "false_positive" | "monitoring";
    track_fragment: Array<ApiSchemas["TrackFragmentPoint"]>;
  };
  EventScore: {
    event_type: "dark_target" | "ais_gap" | "implausible_jump" | "station_degraded";
    fn: number;
    fp: number;
    passed: boolean;
    precision: number | null;
    recall: number | null;
    tp: number;
  };
  EventSummary: {
    batch_id: string;
    confidence: number | null;
    detected_at: string;
    ended_at: string;
    event_id: string;
    event_type: "dark_target" | "ais_gap" | "implausible_jump" | "station_degraded";
    is_current: boolean;
    lat: number | null;
    lon: number | null;
    mmsi: string | null;
    position_uncertainty_m: number | null;
    started_at: string;
    station_id: string | null;
    status: "pending" | "confirmed" | "false_positive" | "monitoring";
  };
  GapEvidence: {
    basis: "fingerprint" | "nearby";
    detection_id: string;
    raw_id: string;
  };
  HealthStatus: {
    status: "ok";
  };
  ImplausibleJumpDetails: {
    distance_m: number;
    elapsed_s: number;
    implied_speed_kn: number | null;
    kind: "implausible_jump";
    same_time_tolerance_m: number | null;
    speed_limit_kn: number;
  };
  IngestResult: {
    batch_id: string;
    content_sha256: string;
    message_count: number;
    new_count: number;
    run_id: string;
  };
  ItemList_BatchItem_: {
    items: Array<ApiSchemas["BatchItem"]>;
    total: number;
  };
  ItemList_Detection_: {
    items: Array<ApiSchemas["Detection"]>;
    total: number;
  };
  ItemList_EventSummary_: {
    items: Array<ApiSchemas["EventSummary"]>;
    total: number;
  };
  ItemList_ModelItem_: {
    items: Array<ApiSchemas["ModelItem"]>;
    total: number;
  };
  ItemList_QuarantineItem_: {
    items: Array<ApiSchemas["QuarantineItem"]>;
    total: number;
  };
  ItemList_RunRecord_: {
    items: Array<ApiSchemas["RunRecord"]>;
    total: number;
  };
  ItemList_Vessel_: {
    items: Array<ApiSchemas["Vessel"]>;
    total: number;
  };
  LabelCounts: {
    known_vessel: number;
    noise: number;
    unknown_target: number;
  };
  ModelItem: {
    avg_duration_ms: number | null;
    detection_count: number;
    feature_version: string;
    first_inferred_at: string | null;
    inference_count: number;
    is_active: boolean;
    label_counts: ApiSchemas["LabelCounts"];
    last_inferred_at: string | null;
    max_duration_ms: number | null;
    model_name: string;
    model_version: string;
  };
  PipelineRunRequest: {
    batch_id: string;
    stage?: "normalize" | "dedupe_validate" | "enrich_correlate" | "serve" | null;
  };
  PipelineRunResponse: {
    batch_id: string;
    run_id: string;
    stages: Array<ApiSchemas["StageSummary"]>;
    stale_stages: Array<"normalize" | "dedupe_validate" | "enrich_correlate" | "serve">;
  };
  QualityReport: {
    batch_id: string;
    content_sha256: string;
    correlation: ApiSchemas["AvailableCorrelation"] | ApiSchemas["UnavailableCorrelation"];
    data_mode: "synthetic" | "live";
    expired_count: number;
    reconciliation: ApiSchemas["Reconciliation"];
    rf_available: boolean;
    sources: Record<"ais" | "rf" | "heartbeat", ApiSchemas["SourceCounts"]>;
    stale_count: number;
    synthetic: boolean;
    total: ApiSchemas["SourceCounts"];
    unavailable_event_types: Array<"dark_target" | "ais_gap" | "implausible_jump" | "station_degraded">;
  };
  QualityScore: {
    quarantined: number;
    score: number | null;
    valid: number;
  };
  QuarantineItem: {
    batch_id: string;
    quarantined_at: string;
    raw_id: string;
    raw_payload: string;
    reasons: Array<ApiSchemas["QuarantineReason"]>;
    received_at: string;
    source: "ais" | "rf" | "heartbeat";
  };
  QuarantineReason: {
    field: string;
    reason: string;
  };
  Reconciliation: {
    events: Array<ApiSchemas["ReconciliationEvent"]>;
    items: Array<ApiSchemas["ReconciliationItem"]>;
    seed: number | null;
    status: "matched" | "mismatched" | "no_ground_truth";
    unreadable_files: Array<string>;
  };
  ReconciliationEvent: {
    detected: number | null;
    difference: number | null;
    injected: number;
    injection: "dark_target" | "ais_gap" | "implausible_jump" | "station_degraded";
  };
  ReconciliationItem: {
    actual: number;
    difference: number;
    expected: number;
    matched: boolean;
    metric: string;
    missing_samples: Array<string>;
    source: string;
    unexpected_samples: Array<string>;
  };
  RecordTrace: {
    batch_id: string;
    clock_offset_ms: number;
    content_hash: string;
    event_time: string | null;
    lat: number | null;
    late_arrival: boolean;
    lon: number | null;
    normalized_json: string;
    position_uncertainty_m: number | null;
    raw_id: string;
    raw_payload: string;
    received_at: string;
    reported_time: string | null;
    source: "ais" | "rf" | "heartbeat";
    station_id: string | null;
  };
  RegionItem: {
    description: string;
    label: string;
    max_lat: number;
    max_lon: number;
    min_lat: number;
    min_lon: number;
    region_id: string;
  };
  RunRecord: {
    batch_id: string;
    duration_ms: number;
    finished_at: string;
    run_id: string;
    source_name: string | null;
    stages: Array<ApiSchemas["StageRecord"]>;
    started_at: string;
    status: "success" | "failed";
  };
  ScoreComponent: {
    name: "spatial" | "temporal" | "fingerprint" | "course";
    value: number;
    weight: number;
  };
  SourceCatalogItem: {
    attribution: string;
    configured: boolean;
    coverage_type: "official_live" | "volunteer_live" | "historical" | "density" | "synthetic";
    implemented: boolean;
    license_name: string;
    limitations: string;
    requires_credentials: boolean;
    source_name: string;
  };
  SourceCounts: {
    balanced: boolean;
    duplicate: number;
    format_normalized: number;
    late_arrival: number;
    missing_value: number;
    quarantined: number;
    received: number;
    time_corrected: number;
    unique: number;
    valid: number;
  };
  StageRecord: {
    duration_ms: number;
    error: string | null;
    finished_at: string;
    input_count: number;
    new_count: number;
    output_count: number;
    stage: "landing" | "normalize" | "dedupe_validate" | "enrich_correlate" | "serve";
    started_at: string;
    status: "success" | "failed";
  };
  StageSummary: {
    duration_ms: number;
    input_count: number;
    new_count: number;
    output_count: number;
    stage: "landing" | "normalize" | "dedupe_validate" | "enrich_correlate" | "serve";
  };
  StationDegradedDetails: {
    abnormal_heartbeats: number;
    duration_s: number;
    kind: "station_degraded";
    max_buffered_records: number;
    min_heartbeats: number;
    offline_heartbeats: number;
    recovered: boolean;
  };
  StationItem: {
    buffered_records: number;
    health: "healthy" | "degraded" | "offline";
    heartbeat_count: number;
    is_stale: boolean;
    last_heartbeat_at: string;
    reported_clock_offset_ms: number;
    reported_status: "online" | "degraded" | "offline";
    station_id: string;
  };
  StationList: {
    items: Array<ApiSchemas["StationItem"]>;
    reference_time: string | null;
    total: number;
  };
  StationTotals: {
    healthy: number;
    total: number;
  };
  SwitchAuditItem: {
    consecutive_recovery_hits: number;
    expired_count: number | null;
    failure_reasons: Array<string>;
    fresh_ratio: number | null;
    http_status: number | null;
    live_count: number | null;
    new_source: string | null;
    previous_source: string | null;
    reason: string;
    region_key: string;
    stale_count: number | null;
    timestamp: string;
    total_records: number | null;
  };
  TrackFragmentPoint: {
    cog: number;
    event_time: string;
    lat: number;
    lon: number;
    raw_id: string;
    side: "before" | "after";
    sog: number;
  };
  TrackPoint: {
    clock_offset_ms: number;
    cog: number;
    event_time: string;
    is_gap: boolean | null;
    is_jump: boolean | null;
    lat: number;
    late_arrival: boolean;
    lon: number;
    raw_id: string;
    segment_break: boolean;
    sog: number;
    station_id: string;
  };
  TrendBucket: {
    bucket_start: string;
    counts: ApiSchemas["EventCounts"];
  };
  UnavailableCorrelation: {
    reason: string;
    status: "not_available";
    success_rate: null;
  };
  VersionedItemList_CorrelationEvidence_: {
    data_version: number;
    items: Array<ApiSchemas["CorrelationEvidence"]>;
    total: number;
  };
  VersionedItemList_GapEvidence_: {
    data_version: number;
    items: Array<ApiSchemas["GapEvidence"]>;
    total: number;
  };
  Vessel: {
    batch_id: string;
    cog: number;
    last_event_time: string;
    last_raw_id: string;
    lat: number;
    lon: number;
    mmsi: string;
    ship_type: string;
    sog: number;
  };
  VesselTrack: {
    mmsi: string;
    points: Array<ApiSchemas["TrackPoint"]>;
    total: number;
  };
}

export interface ApiOperations {
  "GET /api/ais-sources/audit": {
    query: never;
    body: never;
    response: ApiSchemas["AisAuditResponse"];
  };
  "GET /api/ais-sources/coverage": {
    query: never;
    body: never;
    response: ApiSchemas["AisCoverageResponse"];
  };
  "GET /api/ais-sources/regions": {
    query: never;
    body: never;
    response: ApiSchemas["AisRegionsResponse"];
  };
  "GET /api/ais-sources/status": {
    query: never;
    body: never;
    response: ApiSchemas["AisSourcesStatusResponse"];
  };
  "GET /api/batches": {
    query: {
      limit?: number;
      offset?: number;
    };
    body: never;
    response: ApiSchemas["ItemList_BatchItem_"];
  };
  "GET /api/dashboard/summary": {
    query: never;
    body: never;
    response: ApiSchemas["DashboardSummary"];
  };
  "GET /api/detections": {
    query: {
      correlation_status?: "matched" | "unmatched" | null;
      from?: string | null;
      limit?: number;
      offset?: number;
      to?: string | null;
    };
    body: never;
    response: ApiSchemas["ItemList_Detection_"];
  };
  "GET /api/evaluation/report": {
    query: {
      batch_id: string;
    };
    body: never;
    response: ApiSchemas["EvaluationReport"];
  };
  "GET /api/events": {
    query: {
      batch_id?: string | null;
      include_superseded?: boolean;
      limit?: number;
      offset?: number;
      status?: "pending" | "confirmed" | "false_positive" | "monitoring" | null;
      type?: "dark_target" | "ais_gap" | "implausible_jump" | "station_degraded" | null;
    };
    body: never;
    response: ApiSchemas["ItemList_EventSummary_"];
  };
  "GET /api/events/{event_id}": {
    query: never;
    body: never;
    response: ApiSchemas["EventDetail"];
  };
  "GET /api/events/{event_id}/correlations": {
    query: {
      limit?: number;
      offset?: number;
    };
    body: never;
    response: ApiSchemas["VersionedItemList_CorrelationEvidence_"];
  };
  "POST /api/events/{event_id}/disposition": {
    query: never;
    body: ApiSchemas["DispositionRequest"];
    response: ApiSchemas["DispositionResult"];
  };
  "GET /api/events/{event_id}/dispositions/{disposition_id}": {
    query: never;
    body: never;
    response: ApiSchemas["DispositionRecord"];
  };
  "GET /api/events/{event_id}/evidence": {
    query: {
      limit?: number;
      offset?: number;
    };
    body: never;
    response: ApiSchemas["VersionedItemList_GapEvidence_"];
  };
  "POST /api/ingest/batch": {
    query: {
      source_name?: string;
    };
    body: string;
    response: ApiSchemas["IngestResult"];
  };
  "GET /api/models": {
    query: never;
    body: never;
    response: ApiSchemas["ItemList_ModelItem_"];
  };
  "POST /api/pipeline/run": {
    query: never;
    body: ApiSchemas["PipelineRunRequest"];
    response: ApiSchemas["PipelineRunResponse"];
  };
  "GET /api/pipeline/runs": {
    query: {
      batch_id?: string | null;
      limit?: number;
      offset?: number;
    };
    body: never;
    response: ApiSchemas["ItemList_RunRecord_"];
  };
  "GET /api/quality/report": {
    query: {
      batch_id: string;
    };
    body: never;
    response: ApiSchemas["QualityReport"];
  };
  "GET /api/quarantine": {
    query: {
      batch_id?: string | null;
      limit?: number;
      offset?: number;
    };
    body: never;
    response: ApiSchemas["ItemList_QuarantineItem_"];
  };
  "GET /api/stations": {
    query: never;
    body: never;
    response: ApiSchemas["StationList"];
  };
  "GET /api/vessels": {
    query: {
      limit?: number;
      offset?: number;
    };
    body: never;
    response: ApiSchemas["ItemList_Vessel_"];
  };
  "GET /api/vessels/{mmsi}/track": {
    query: {
      from?: string | null;
      limit?: number;
      to?: string | null;
    };
    body: never;
    response: ApiSchemas["VesselTrack"];
  };
  "GET /healthz": {
    query: never;
    body: never;
    response: ApiSchemas["HealthStatus"];
  };
  "GET /readyz": {
    query: never;
    body: never;
    response: ApiSchemas["HealthStatus"];
  };
}
