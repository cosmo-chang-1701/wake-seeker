// 此檔案由 apps/web/scripts/generate-api-types.mjs 依 apps/api/openapi.json 自動產生。
// 請勿手動編輯；後端 schema 變更後請執行 npm --prefix apps/web run generate:api。

export interface ApiSchemas {
  AbCompareReportResponse: {
    is_synthetic: boolean;
    sample_count: number;
    seed: number;
    summary: string;
    test_size: number;
    variants: Array<ApiSchemas["AbVariantResultResponse"]>;
    winner_by_f1: string;
  };
  AbCompareRequest: {
    coa_weights_a?: ApiSchemas["CoaWeightsReplayInput"] | null;
    coa_weights_b?: ApiSchemas["CoaWeightsReplayInput"] | null;
    sample_count?: number;
    seed?: number;
    threshold_a?: number;
    threshold_b?: number;
  };
  AbVariantResultResponse: {
    coa_adoption_rate: number | null;
    f1: number;
    fn: number;
    fp: number;
    kind: "rule_vs_ml" | "threshold" | "coa_weights";
    mean_closure_time_s: number | null;
    precision: number;
    recall: number;
    report_hash: string;
    top_action_type: string;
    variant_name: string;
  };
  ActionPlanResponse: {
    action_type: "increase_sampling" | "dispatch_uav" | "notify_patrol_vessel" | "contact_port" | "continue_monitoring";
    approval_level: "low" | "medium" | "high";
    case_id: string;
    coverage_gain: number;
    decided_at: string | null;
    decided_by: string | null;
    decided_role: string | null;
    decision_reason: string | null;
    factors: Array<ApiSchemas["PlanFactorResponse"]>;
    is_synthetic: boolean;
    label: string;
    plan_id: string;
    proposed_at: string;
    proposed_by: string;
    risk_score: number;
    status: "proposed" | "approved" | "rejected";
    synthetic_cost: number;
    task_id: string | null;
    time_to_effect_min: number;
    total_score: number;
    weights: ApiSchemas["CoaWeightsResponse"];
  };
  AisAuditResponse: {
    items: Array<ApiSchemas["SwitchAuditItem"]>;
    mode_audit?: Array<ApiSchemas["AisModeAuditItem"]>;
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
  AisModeAuditItem: {
    action: "mode_changed" | "permission_denied";
    actor: string;
    actor_role: string;
    audit_id: string;
    created_at: string;
    new_mode: "synthetic" | "live";
    previous_mode: "synthetic" | "live" | null;
    reason: string;
  };
  AisModeUpdateRequest: {
    actor?: string;
    mode: "synthetic" | "live";
    reason?: string;
  };
  AisModeUpdateResponse: {
    available_event_types: Array<"dark_target" | "ais_gap" | "implausible_jump" | "station_degraded">;
    is_synthetic: boolean;
    mode: "synthetic" | "live";
    previous_mode: "synthetic" | "live" | null;
    reason: string;
    rf_available: boolean;
    unavailable_event_types: Array<"dark_target" | "ais_gap" | "implausible_jump" | "station_degraded">;
    unavailable_notice: string | null;
    updated_at: string;
    updated_by: string;
    updated_role: string;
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
  AnalyzeRiskRequest: {
    age_s?: number | null;
    data_mode: "synthetic" | "live";
    features: ApiSchemas["FusionFeatureValues"];
    fn_cost?: number;
    fp_cost?: number;
    high_margin?: number;
    mmsi?: string | null;
    persist?: boolean;
    position_at: string;
    rf_available: boolean;
    source: string;
    station?: string | null;
    track_id?: string | null;
  };
  ApprovePlanRequest: {
    actor: string;
    assignee?: string | null;
    reason: string;
  };
  ApprovePlanResponse: {
    plan: ApiSchemas["ActionPlanResponse"];
    task: ApiSchemas["WorkflowTaskResponse"];
  };
  AssetResponse: {
    asset_id: string;
    asset_type: "sensor_station" | "uav" | "patrol_vessel" | "shore_station";
    availability: "available" | "busy" | "maintenance" | "offline";
    is_synthetic: boolean;
    lat: number | null;
    lon: number | null;
    name: string;
    schema_version: number;
    synthetic_cost: number;
    updated_at: string;
  };
  AssociationDecisionRequest: {
    actor: string;
    decision: "confirmed" | "rejected";
    reason: string;
  };
  AssociationEvidenceResponse: {
    age_s?: number | null;
    batch_id?: string | null;
    correlation_id?: string | null;
    detection_id?: string | null;
    position_at?: string | null;
    raw_id?: string | null;
    source?: string | null;
    station?: string | null;
  };
  AssociationResponse: {
    association_id: string;
    confidence: number;
    decided_at: string | null;
    decided_by: string | null;
    decision_reason: string | null;
    emitter_id: string | null;
    evidence: ApiSchemas["AssociationEvidenceResponse"];
    proposed_at: string;
    proposed_by: string;
    reason: string;
    schema_version: number;
    status: "suggested" | "confirmed" | "rejected";
    track_id: string;
    vessel_mmsi: string | null;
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
  CoaWeightsInput: {
    cost_weight?: number;
    coverage_weight?: number;
    risk_weight?: number;
    speed_weight?: number;
  };
  CoaWeightsReplayInput: {
    cost_weight?: number;
    coverage_weight?: number;
    risk_weight?: number;
    speed_weight?: number;
  };
  CoaWeightsResponse: {
    cost_weight: number;
    coverage_weight: number;
    risk_weight: number;
    speed_weight: number;
  };
  CoastingAssessmentResponse: {
    coasting_threshold_s: number;
    gap_s: number;
    is_coasting: boolean;
    projected_lat: number;
    projected_lon: number;
    reacquisition_recommendations: Array<string>;
    uncertainty_radius_m: number;
  };
  ComparisonReportResponse: {
    dataset_is_synthetic: boolean;
    fn_cost: number;
    fp_cost: number;
    limitations: Array<string>;
    logistic: ApiSchemas["ModelEvaluationResponse"];
    mode: "full" | "ais_only";
    rule_baseline: ApiSchemas["ModelEvaluationResponse"];
    seed: number;
    split_mode: "by_vessel" | "by_time";
    test_size: number;
    threshold: number;
    train_size: number;
  };
  ConfidenceCounts: {
    high: number;
    low: number;
    medium: number;
  };
  ConfusionMatrixResponse: {
    accuracy: number;
    f1: number;
    fn: number;
    fp: number;
    precision: number;
    recall: number;
    tn: number;
    total: number;
    tp: number;
  };
  ContributingFactorResponse: {
    contribution: number;
    factor: string;
    note: string;
    value: number | null;
    weight: number;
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
  CreateWorkflowCaseRequest: {
    actor: string;
    age_s?: number | null;
    assignee?: string | null;
    event_id?: string | null;
    lat?: number | null;
    lon?: number | null;
    position_at?: string | null;
    severity: "low" | "medium" | "high";
    sla_due_at?: string | null;
    source: string;
    station?: string | null;
    title: string;
    track_id?: string | null;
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
  DetectionItemResponse: {
    age_s: number | null;
    cog: number | null;
    confidence: number | null;
    created_at: string;
    current_track_id: string | null;
    detection_id: string;
    emitter_id: string | null;
    lat: number;
    lon: number;
    mmsi: string | null;
    original_track_id: string | null;
    position_at: string;
    position_at_ms: number;
    raw_id: string;
    received_at: string;
    schema_version: number;
    sog: number | null;
    source: string;
    station: string | null;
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
  EmitterResponse: {
    created_at: string;
    created_by: string;
    emitter_id: string;
    feature_version: string;
    fingerprint_id: string;
    freq_band_mhz: string | null;
    schema_version: number;
  };
  ErrorBody: {
    error: ApiSchemas["ErrorDetail"];
  };
  ErrorDetail: {
    code: string;
    message: string;
  };
  EscalateSlaRequest: {
    actor: string;
    now?: string | null;
    reason?: string;
  };
  EscalateSlaResponse: {
    cases: Array<ApiSchemas["WorkflowCaseResponse"]>;
    escalated_count: number;
  };
  EvaluateRequest: {
    epochs?: number;
    fn_cost?: number;
    fp_cost?: number;
    l2_lambda?: number;
    learning_rate?: number;
    mode?: "full" | "ais_only";
    sample_count?: number;
    seed?: number;
    split_mode?: "by_vessel" | "by_time";
    test_fraction?: number;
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
  FailureCaseResponse: {
    actual_label: number;
    error_type: "false_positive" | "false_negative";
    mmsi: string;
    predicted_label: number;
    probability: number;
    sample_id: string;
    scenario_tag: string;
  };
  FeatureDefinitionResponse: {
    ais_only_eligible: boolean;
    description: string;
    group: "ais_behavior" | "rf_signal" | "station_health" | "spatiotemporal" | "freshness_provenance";
    leakage_risk: string;
    missing_strategy: string;
    name: string;
    unit: string;
  };
  FeatureDictionaryResponse: {
    ais_only_feature_names: Array<string>;
    feature_version: string;
    features: Array<ApiSchemas["FeatureDefinitionResponse"]>;
    full_feature_names: Array<string>;
    rf_feature_names: Array<string>;
  };
  FusionFeatureValues: {
    ais_gap_minutes?: number | null;
    course_change_deg?: number | null;
    distance_to_shore_km?: number | null;
    dwell_minutes?: number | null;
    hour_cos?: number | null;
    hour_sin?: number | null;
    is_official_source?: number | null;
    position_age_s?: number | null;
    rf_detection_count?: number | null;
    rf_fingerprint_similarity?: number | null;
    rf_missing?: number | null;
    rf_signal_dbm?: number | null;
    rf_uncertainty_m?: number | null;
    sog_kn?: number | null;
    speed_delta_kn?: number | null;
    station_health_score?: number | null;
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
  InferenceRecordResponse: {
    age_s: number | null;
    confidence: number;
    contributing_factors: Array<ApiSchemas["ContributingFactorResponse"]>;
    data_mode: "synthetic" | "live";
    disclaimer: string;
    feature_version: string;
    inference_id: string;
    inferred_at: string;
    input_hash: string;
    mode: "full" | "ais_only";
    model_name: string;
    model_version: string;
    performance_claim_allowed: boolean;
    position_at: string;
    rf_available: boolean;
    risk_level: "low" | "medium" | "high";
    risk_score: number;
    source: string;
    station: string | null;
    threshold_used: number;
  };
  IngestResult: {
    batch_id: string;
    content_sha256: string;
    message_count: number;
    new_count: number;
    run_id: string;
  };
  ItemList_AssetResponse_: {
    items: Array<ApiSchemas["AssetResponse"]>;
    total: number;
  };
  ItemList_AssociationResponse_: {
    items: Array<ApiSchemas["AssociationResponse"]>;
    total: number;
  };
  ItemList_BatchItem_: {
    items: Array<ApiSchemas["BatchItem"]>;
    total: number;
  };
  ItemList_Detection_: {
    items: Array<ApiSchemas["Detection"]>;
    total: number;
  };
  ItemList_EmitterResponse_: {
    items: Array<ApiSchemas["EmitterResponse"]>;
    total: number;
  };
  ItemList_EventSummary_: {
    items: Array<ApiSchemas["EventSummary"]>;
    total: number;
  };
  ItemList_InferenceRecordResponse_: {
    items: Array<ApiSchemas["InferenceRecordResponse"]>;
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
  ItemList_TrackSummaryResponse_: {
    items: Array<ApiSchemas["TrackSummaryResponse"]>;
    total: number;
  };
  ItemList_Vessel_: {
    items: Array<ApiSchemas["Vessel"]>;
    total: number;
  };
  ItemList_WorkflowAuditEntryResponse_: {
    items: Array<ApiSchemas["WorkflowAuditEntryResponse"]>;
    total: number;
  };
  ItemList_WorkflowCaseResponse_: {
    items: Array<ApiSchemas["WorkflowCaseResponse"]>;
    total: number;
  };
  LabelCounts: {
    known_vessel: number;
    noise: number;
    unknown_target: number;
  };
  LayeredMetricsResponse: {
    coa_adoption_rate: number | null;
    f1: number;
    fn: number;
    fp: number;
    layer_key: string;
    mean_closure_time_s: number | null;
    mean_detection_latency_s: number | null;
    mean_human_confirm_time_s: number | null;
    performance_claim_allowed: boolean;
    precision: number;
    recall: number;
    sample_count: number;
    tn: number;
    tp: number;
  };
  LineageAssociationSnapshotItem: {
    association_id: string;
    snapshot_json: string;
    status?: string | null;
  };
  LineageDetectionLinkItem: {
    detection_id: string;
    track_id: string;
  };
  LineageEventResponse: {
    actor: string;
    confidence: number | null;
    created_at: string;
    detection_ids: Array<string>;
    event_kind: "create" | "status_change" | "merge" | "split" | "close" | "revert" | "association_decision";
    lineage_id: string;
    new_snapshot: ApiSchemas["LineageSnapshotResponse"];
    previous_snapshot: ApiSchemas["LineageSnapshotResponse"];
    primary_track_id: string;
    reason: string;
    reverted_lineage_id: string | null;
    schema_version: number;
    secondary_track_id: string | null;
  };
  LineageRevertRequest: {
    actor: string;
    reason: string;
  };
  LineageSnapshotResponse: {
    associations: Array<ApiSchemas["LineageAssociationSnapshotItem"]>;
    detections: Array<ApiSchemas["LineageDetectionLinkItem"]>;
    tracks: Array<ApiSchemas["LineageTrackSnapshotItem"]>;
  };
  LineageTrackSnapshotItem: {
    merged_into_track_id?: string | null;
    snapshot_json: string;
    status?: string | null;
    track_id: string;
    updated_at?: string | null;
  };
  LinkedEventItemResponse: {
    confidence: number | null;
    ended_at: string;
    event_id: string;
    event_type: string;
    is_current: boolean;
    lat: number | null;
    lon: number | null;
    started_at: string;
    status: string;
  };
  ModelContractResponse: {
    bias: number;
    data_mode: "synthetic" | "live";
    feature_names: Array<string>;
    feature_version: string;
    means: Array<number>;
    mode: "full" | "ais_only";
    model_name: string;
    model_version: string;
    stds: Array<number>;
    threshold: number;
    weights: Array<number>;
  };
  ModelEvaluationResponse: {
    confusion: ApiSchemas["ConfusionMatrixResponse"];
    contract: ApiSchemas["ModelContractResponse"];
    failure_cases: Array<ApiSchemas["FailureCaseResponse"]>;
    sample_count: number;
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
  OntologySyncRequest: {
    actor?: string;
    batch_id: string;
    reference_now?: string | null;
  };
  OntologySyncResponse: {
    associations_created: number;
    batch_id: string;
    detections_created: number;
    emitters_created: number;
    events_linked: number;
    schema_version: number;
    stations_upserted: number;
    tracks_created: number;
    tracks_updated: number;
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
  PlanFactorResponse: {
    contribution: number;
    name: string;
    normalized_value: number;
    note: string;
    raw_value: number;
    weight: number;
  };
  PredictTrackRequest: {
    age_s?: number | null;
    coasting_threshold_s?: number;
    cog_deg: number;
    drift_sigma_m_per_min?: number;
    horizons_s?: Array<number>;
    lat: number;
    lon: number;
    mmsi?: string | null;
    now?: string | null;
    persist?: boolean;
    position_at: string;
    sog_kn: number;
    source: string;
    speed_sigma_kn?: number;
    station?: string | null;
    track_id?: string | null;
    uncertainty_m?: number;
  };
  PredictTrackResponse: {
    age_s: number | null;
    coasting: ApiSchemas["CoastingAssessmentResponse"] | null;
    mmsi: string | null;
    persisted_prediction_ids: Array<string>;
    position_at: string;
    predictions: Array<ApiSchemas["PredictionPointResponse"]>;
    source: string;
    station: string | null;
    track_id: string | null;
  };
  PredictionPointResponse: {
    bearing_deg: number;
    horizon_s: number;
    predicted_lat: number;
    predicted_lon: number;
    semi_major_m: number;
    semi_minor_m: number;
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
  RbacMatrixResponse: {
    all_permissions: Array<"workflow:read" | "workflow:triage" | "workflow:assign" | "workflow:monitor" | "workflow:resolve" | "workflow:dismiss" | "workflow:escalate" | "coa:propose" | "coa:approve_low" | "coa:approve_medium" | "coa:approve_high" | "task:execute" | "audit:read">;
    roles: Array<ApiSchemas["RolePermissionsResponse"]>;
  };
  RecommendPlansRequest: {
    actor: string;
    weights?: ApiSchemas["CoaWeightsInput"];
  };
  RecommendPlansResponse: {
    case_id: string;
    plans: Array<ApiSchemas["ActionPlanResponse"]>;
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
  RejectPlanRequest: {
    actor: string;
    reason: string;
  };
  ReplayReportResponse: {
    by_freshness: Array<ApiSchemas["LayeredMetricsResponse"]>;
    by_source: Array<ApiSchemas["LayeredMetricsResponse"]>;
    feature_version: string;
    is_synthetic: boolean;
    limitations: Array<string>;
    model_name: string;
    model_version: string;
    overall_metrics: ApiSchemas["LayeredMetricsResponse"];
    report_hash: string;
    report_markdown: string;
    seed: number;
    source: string;
    steps: Array<ApiSchemas["ReplayStepResponse"]>;
    thresholds: ApiSchemas["ReplayThresholdsResponse"];
    total_steps: number;
  };
  ReplayRunRequest: {
    coa_weights?: ApiSchemas["CoaWeightsReplayInput"] | null;
    fn_cost?: number;
    fp_cost?: number;
    sample_count?: number;
    seed?: number;
    use_ml?: boolean;
  };
  ReplayStepResponse: {
    age_s: number | null;
    freshness_layer: "live" | "stale" | "expired";
    position_at: string;
    seq: number;
    source: string;
    source_layer: "official_live" | "volunteer_live" | "synthetic" | "historical";
    station: string | null;
    step_kind: "detection" | "fusion" | "event" | "disposition" | "action_plan" | "closure";
    summary: string;
    timestamp: string;
  };
  ReplayThresholdsResponse: {
    fn_cost: number;
    fp_cost: number;
    risk_threshold: number;
  };
  RiskAssessmentResponse: {
    age_s: number | null;
    confidence: number;
    contributing_factors: Array<ApiSchemas["ContributingFactorResponse"]>;
    data_mode: "synthetic" | "live";
    disclaimer: string;
    feature_record_id: string | null;
    feature_version: string;
    inference_id: string | null;
    input_hash: string;
    mode: "full" | "ais_only";
    model_name: string;
    model_version: string;
    performance_claim_allowed: boolean;
    position_at: string;
    rf_available: boolean;
    rf_missing: number;
    risk_level: "low" | "medium" | "high";
    risk_score: number;
    source: string;
    station: string | null;
    threshold_used: number;
  };
  RolePermissionsResponse: {
    permissions: Array<"workflow:read" | "workflow:triage" | "workflow:assign" | "workflow:monitor" | "workflow:resolve" | "workflow:dismiss" | "workflow:escalate" | "coa:propose" | "coa:approve_low" | "coa:approve_medium" | "coa:approve_high" | "task:execute" | "audit:read">;
    role: "viewer" | "operator" | "approver" | "admin";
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
  TaskApprovalRecordResponse: {
    action_type?: string | null;
    approval_level?: string | null;
    case_id?: string | null;
    decided_at?: string | null;
    decided_by?: string | null;
    decided_role?: string | null;
    decision_reason?: string | null;
    plan_id?: string | null;
  };
  TimelineEntryDetailsResponse: {
    confidence?: number | null;
    current_track_id?: string | null;
    decision_reason?: string | null;
    detection_count?: number | null;
    emitter_id?: string | null;
    ended_at?: string | null;
    event_kind?: string | null;
    event_type?: string | null;
    is_current?: boolean | null;
    mmsi?: string | null;
    original_track_id?: string | null;
    primary_track_id?: string | null;
    raw_id?: string | null;
    reason?: string | null;
    reverted_lineage_id?: string | null;
    secondary_track_id?: string | null;
    status?: string | null;
  };
  TimelineEntryResponse: {
    actor: string | null;
    age_s: number | null;
    details: ApiSchemas["TimelineEntryDetailsResponse"];
    entry_kind: "detection" | "lineage" | "association" | "event";
    position_at: string | null;
    reference_id: string;
    source: string | null;
    station: string | null;
    summary: string;
    timestamp: string;
  };
  TrackDetailResponse: {
    associations: Array<ApiSchemas["AssociationResponse"]>;
    detections: Array<ApiSchemas["DetectionItemResponse"]>;
    events: Array<ApiSchemas["LinkedEventItemResponse"]>;
    lineage: Array<ApiSchemas["LineageEventResponse"]>;
    track: ApiSchemas["TrackSummaryResponse"];
    uncertainty_ellipse: ApiSchemas["UncertaintyEllipseResponse"];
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
  TrackMergeRequest: {
    actor: string;
    confidence?: number | null;
    primary_track_id: string;
    reason: string;
    secondary_track_id: string;
  };
  TrackMergeResponse: {
    lineage: ApiSchemas["LineageEventResponse"];
    primary_track: ApiSchemas["TrackSummaryResponse"];
    secondary_track: ApiSchemas["TrackSummaryResponse"];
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
  TrackSplitRequest: {
    actor: string;
    confidence?: number | null;
    detection_ids: Array<string>;
    reason: string;
  };
  TrackSplitResponse: {
    lineage: ApiSchemas["LineageEventResponse"];
    new_track: ApiSchemas["TrackSummaryResponse"];
    source_track: ApiSchemas["TrackSummaryResponse"];
  };
  TrackStatusChangeRequest: {
    actor: string;
    confidence?: number | null;
    new_status: "tentative" | "confirmed" | "coasting" | "closed";
    reason: string;
  };
  TrackStatusChangeResponse: {
    lineage: ApiSchemas["LineageEventResponse"];
    track: ApiSchemas["TrackSummaryResponse"];
  };
  TrackSummaryResponse: {
    confidence: number;
    created_at: string;
    created_by: string;
    detection_count: number;
    emitter_id: string | null;
    last_age_s: number | null;
    last_cog: number | null;
    last_lat: number;
    last_lon: number;
    last_position_at: string;
    last_position_at_ms: number;
    last_sog: number | null;
    last_source: string;
    last_station: string | null;
    merged_into_track_id: string | null;
    reason: string;
    schema_version: number;
    status: "tentative" | "confirmed" | "coasting" | "closed";
    track_id: string;
    uncertainty_ellipse: ApiSchemas["UncertaintyEllipseResponse"];
    updated_at: string;
    vessel_mmsi: string | null;
  };
  TrackTimelineResponse: {
    items: Array<ApiSchemas["TimelineEntryResponse"]>;
    total: number;
    track_id: string;
  };
  TransitionCaseRequest: {
    actor: string;
    assignee?: string | null;
    dismissal_reason_code?: "false_alarm" | "known_traffic" | "sensor_artifact" | "duplicate_event" | "other" | null;
    expected_status?: "new" | "triaged" | "assigned" | "monitoring" | "resolved" | "dismissed" | null;
    reason: string;
    target_status: "triaged" | "assigned" | "monitoring" | "resolved" | "dismissed";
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
  UncertaintyEllipseResponse: {
    bearing_deg: number;
    semi_major_m: number;
    semi_minor_m: number;
  };
  UnifiedAuditEventResponse: {
    action: string;
    actor: string;
    actor_role: string | null;
    audit_key: string;
    masking_level: "strict" | "partial" | "operational" | "full";
    note_or_reason: string;
    record_id: string;
    reference_id: string | null;
    table_name: string;
    timestamp: string;
  };
  UnifiedAuditListResponse: {
    effective_role: "viewer" | "operator" | "approver" | "admin";
    items: Array<ApiSchemas["UnifiedAuditEventResponse"]>;
    masking_level: "strict" | "partial" | "operational" | "full";
    total: number;
  };
  UpdateTaskExecutionRequest: {
    actor: string;
    assignee?: string | null;
    result_summary: string;
    status: "draft" | "approved" | "in_progress" | "completed" | "cancelled";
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
  WorkflowAuditDetailsResponse: {
    action_type?: string | null;
    approval_level?: string | null;
    assignee?: string | null;
    dismissal_reason_code?: string | null;
    execution_status?: string | null;
    operation?: string | null;
    raw_role?: string | null;
    required_permission?: string | null;
    result_summary?: string | null;
    severity?: string | null;
    sla_due_at?: string | null;
    total_score?: number | null;
  };
  WorkflowAuditEntryResponse: {
    action: "case_created" | "status_transition" | "sla_escalated" | "plan_proposed" | "plan_approved" | "plan_rejected" | "task_execution_updated" | "permission_denied";
    actor: string;
    actor_role: string;
    audit_id: string;
    case_id: string | null;
    created_at: string;
    details: ApiSchemas["WorkflowAuditDetailsResponse"];
    new_status: string | null;
    plan_id: string | null;
    previous_status: string | null;
    reason: string;
    task_id: string | null;
  };
  WorkflowCaseDetailResponse: {
    audit: Array<ApiSchemas["WorkflowAuditEntryResponse"]>;
    case: ApiSchemas["WorkflowCaseResponse"];
    plans: Array<ApiSchemas["ActionPlanResponse"]>;
    tasks: Array<ApiSchemas["WorkflowTaskResponse"]>;
  };
  WorkflowCaseResponse: {
    age_s: number | null;
    assignee: string | null;
    case_id: string;
    created_at: string;
    created_by: string;
    dismissal_reason_code: "false_alarm" | "known_traffic" | "sensor_artifact" | "duplicate_event" | "other" | null;
    escalated: boolean;
    escalated_at: string | null;
    event_id: string | null;
    lat: number | null;
    lon: number | null;
    position_at: string | null;
    severity: "low" | "medium" | "high";
    sla_due_at: string;
    sla_due_at_ms: number;
    sla_overdue: boolean;
    source: string;
    station: string | null;
    status: "new" | "triaged" | "assigned" | "monitoring" | "resolved" | "dismissed";
    title: string;
    track_id: string | null;
    updated_at: string;
  };
  WorkflowTaskResponse: {
    approval_record: ApiSchemas["TaskApprovalRecordResponse"] | null;
    asset_id: string | null;
    assignee: string | null;
    created_at: string;
    created_by: string;
    event_id: string | null;
    reason: string;
    schema_version: number;
    status: "draft" | "approved" | "in_progress" | "completed" | "cancelled";
    task_id: string;
    updated_at: string;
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
  "POST /api/ais-sources/mode": {
    query: never;
    body: ApiSchemas["AisModeUpdateRequest"];
    response: ApiSchemas["AisModeUpdateResponse"];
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
  "GET /api/audit/events": {
    query: {
      limit?: number;
      offset?: number;
      table_filter?: "all" | "workflow_audit_log" | "event_dispositions" | "track_lineage_events" | "fusion_inference_records" | "ais_mode_audit_log";
    };
    body: never;
    response: ApiSchemas["UnifiedAuditListResponse"];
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
  "POST /api/fusion/analyze-risk": {
    query: never;
    body: ApiSchemas["AnalyzeRiskRequest"];
    response: ApiSchemas["RiskAssessmentResponse"];
  };
  "POST /api/fusion/evaluate": {
    query: never;
    body: ApiSchemas["EvaluateRequest"];
    response: ApiSchemas["ComparisonReportResponse"];
  };
  "GET /api/fusion/feature-dictionary": {
    query: never;
    body: never;
    response: ApiSchemas["FeatureDictionaryResponse"];
  };
  "GET /api/fusion/inferences": {
    query: {
      limit?: number;
      offset?: number;
    };
    body: never;
    response: ApiSchemas["ItemList_InferenceRecordResponse_"];
  };
  "POST /api/fusion/predict-track": {
    query: never;
    body: ApiSchemas["PredictTrackRequest"];
    response: ApiSchemas["PredictTrackResponse"];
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
  "GET /api/ontology/assets": {
    query: {
      limit?: number;
      offset?: number;
    };
    body: never;
    response: ApiSchemas["ItemList_AssetResponse_"];
  };
  "GET /api/ontology/associations": {
    query: {
      limit?: number;
      offset?: number;
      status?: "suggested" | "confirmed" | "rejected" | null;
      track_id?: string | null;
    };
    body: never;
    response: ApiSchemas["ItemList_AssociationResponse_"];
  };
  "POST /api/ontology/associations/{association_id}/decision": {
    query: never;
    body: ApiSchemas["AssociationDecisionRequest"];
    response: ApiSchemas["AssociationResponse"];
  };
  "GET /api/ontology/emitters": {
    query: {
      limit?: number;
      offset?: number;
    };
    body: never;
    response: ApiSchemas["ItemList_EmitterResponse_"];
  };
  "POST /api/ontology/lineage/{lineage_id}/revert": {
    query: never;
    body: ApiSchemas["LineageRevertRequest"];
    response: ApiSchemas["LineageEventResponse"];
  };
  "POST /api/ontology/sync": {
    query: never;
    body: ApiSchemas["OntologySyncRequest"];
    response: ApiSchemas["OntologySyncResponse"];
  };
  "GET /api/ontology/tracks": {
    query: {
      include_closed?: boolean;
      limit?: number;
      offset?: number;
      status?: "tentative" | "confirmed" | "coasting" | "closed" | null;
    };
    body: never;
    response: ApiSchemas["ItemList_TrackSummaryResponse_"];
  };
  "POST /api/ontology/tracks/merge": {
    query: never;
    body: ApiSchemas["TrackMergeRequest"];
    response: ApiSchemas["TrackMergeResponse"];
  };
  "GET /api/ontology/tracks/{track_id}": {
    query: never;
    body: never;
    response: ApiSchemas["TrackDetailResponse"];
  };
  "POST /api/ontology/tracks/{track_id}/split": {
    query: never;
    body: ApiSchemas["TrackSplitRequest"];
    response: ApiSchemas["TrackSplitResponse"];
  };
  "POST /api/ontology/tracks/{track_id}/status": {
    query: never;
    body: ApiSchemas["TrackStatusChangeRequest"];
    response: ApiSchemas["TrackStatusChangeResponse"];
  };
  "GET /api/ontology/tracks/{track_id}/timeline": {
    query: never;
    body: never;
    response: ApiSchemas["TrackTimelineResponse"];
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
  "POST /api/replay/ab-compare": {
    query: never;
    body: ApiSchemas["AbCompareRequest"];
    response: ApiSchemas["AbCompareReportResponse"];
  };
  "POST /api/replay/run": {
    query: never;
    body: ApiSchemas["ReplayRunRequest"];
    response: ApiSchemas["ReplayReportResponse"];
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
  "GET /api/workflow/audit": {
    query: {
      action?: "case_created" | "status_transition" | "sla_escalated" | "plan_proposed" | "plan_approved" | "plan_rejected" | "task_execution_updated" | "permission_denied" | null;
      case_id?: string | null;
      limit?: number;
      offset?: number;
    };
    body: never;
    response: ApiSchemas["ItemList_WorkflowAuditEntryResponse_"];
  };
  "GET /api/workflow/cases": {
    query: {
      escalated_only?: boolean;
      limit?: number;
      offset?: number;
      severity?: "high" | "medium" | "low" | null;
      status?: "new" | "triaged" | "assigned" | "monitoring" | "resolved" | "dismissed" | null;
    };
    body: never;
    response: ApiSchemas["ItemList_WorkflowCaseResponse_"];
  };
  "POST /api/workflow/cases": {
    query: never;
    body: ApiSchemas["CreateWorkflowCaseRequest"];
    response: ApiSchemas["WorkflowCaseResponse"];
  };
  "POST /api/workflow/cases/escalate-sla": {
    query: never;
    body: ApiSchemas["EscalateSlaRequest"];
    response: ApiSchemas["EscalateSlaResponse"];
  };
  "GET /api/workflow/cases/{case_id}": {
    query: never;
    body: never;
    response: ApiSchemas["WorkflowCaseDetailResponse"];
  };
  "POST /api/workflow/cases/{case_id}/plans/recommend": {
    query: never;
    body: ApiSchemas["RecommendPlansRequest"];
    response: ApiSchemas["RecommendPlansResponse"];
  };
  "POST /api/workflow/cases/{case_id}/transition": {
    query: never;
    body: ApiSchemas["TransitionCaseRequest"];
    response: ApiSchemas["WorkflowCaseResponse"];
  };
  "POST /api/workflow/plans/{plan_id}/approve": {
    query: never;
    body: ApiSchemas["ApprovePlanRequest"];
    response: ApiSchemas["ApprovePlanResponse"];
  };
  "POST /api/workflow/plans/{plan_id}/reject": {
    query: never;
    body: ApiSchemas["RejectPlanRequest"];
    response: ApiSchemas["ActionPlanResponse"];
  };
  "GET /api/workflow/rbac/matrix": {
    query: never;
    body: never;
    response: ApiSchemas["RbacMatrixResponse"];
  };
  "POST /api/workflow/tasks/{task_id}/execution": {
    query: never;
    body: ApiSchemas["UpdateTaskExecutionRequest"];
    response: ApiSchemas["WorkflowTaskResponse"];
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
