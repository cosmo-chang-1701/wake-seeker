import type {
  ConfidenceLevel,
  EventStatus,
  EventType,
  OperatorRole,
  ScoreComponentName,
} from "./api/types";

export const EVENT_TYPE_LABELS: Record<EventType, string> = {
  dark_target: "無 AIS 目標",
  ais_gap: "AIS 中斷",
  implausible_jump: "位置跳變",
  station_degraded: "感測站異常",
};

export const EVENT_STATUS_LABELS: Record<EventStatus, string> = {
  pending: "待確認",
  confirmed: "已確認",
  false_positive: "誤報",
  monitoring: "持續觀察",
};

export const ROLE_LABELS: Record<OperatorRole, string> = {
  duty_operator: "值班操作員",
  data_engineer: "資料工程師",
  system_admin: "系統管理員",
};

export const CONFIDENCE_LEVEL_LABELS: Record<ConfidenceLevel, string> = {
  high: "高",
  medium: "中",
  low: "低",
};

export const SCORE_COMPONENT_LABELS: Record<ScoreComponentName, string> = {
  spatial: "空間距離",
  temporal: "時間差",
  fingerprint: "射頻指紋",
  course: "航向",
};

/** 一律以 UTC 顯示，避免操作員的瀏覽器時區造成時間判讀不一致 */
export function formatTime(value: string): string {
  const time = new Date(value);
  if (Number.isNaN(time.getTime())) {
    return value;
  }
  return `${time.toISOString().slice(0, 19).replace("T", " ")} UTC`;
}
