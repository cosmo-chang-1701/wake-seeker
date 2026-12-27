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
  started_at: string;
  ended_at: string;
  lat: number;
  lon: number;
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
  /** 新到舊 */
  dispositions: DispositionRecord[];
}

export type DarkTargetLabel = "known_vessel" | "unknown_target" | "noise";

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
      evidence: { raw_id: string; detection_id: string; basis: "fingerprint" | "nearby" }[];
    }
  | {
      kind: "implausible_jump";
      implied_speed_kn: number | null;
      speed_limit_kn: number;
      distance_m: number;
      elapsed_s: number;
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
  kind: "rf_ais" | "ais_track";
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
  source: "ais" | "rf" | "heartbeat";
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
}

export interface DispositionResult {
  event: EventSummary;
  disposition: DispositionRecord;
}
