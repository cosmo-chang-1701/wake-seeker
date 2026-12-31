import type {
  ConfidenceLevel,
  EventStatus,
  EventType,
  MessageSource,
  OperatorRole,
  ReconciliationStatus,
  ReportedStationStatus,
  ScoreComponentName,
  StageName,
  StageState,
  StationHealth,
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

/** 網址與下拉選單的值都是任意字串，收窄後才能當成查詢條件 */
export function isEventStatus(value: string): value is EventStatus {
  return Object.hasOwn(EVENT_STATUS_LABELS, value);
}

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

export const STAGE_LABELS: Record<StageName, string> = {
  landing: "原始落地",
  normalize: "正規化",
  dedupe_validate: "去重與驗證",
  enrich_correlate: "特徵與關聯",
  serve: "服務與事件",
};

// 識別字、批次編號、檔名與路徑中的片段不可換掉（normalize_batch、batch-serve、serve.py、/api/serve）；
// 句尾的句點不算檔名
const STAGE_ID_PATTERN = new RegExp(
  ` *(?<![\\w./-])(${Object.keys(STAGE_LABELS).join("|")})(?![\\w/-]|\\.\\w) *`,
  "g",
);

/** 後端訊息以代號指稱階段（API 呼叫端需要代號），只在畫面端換成中文名稱 */
export function localizeStageNames(message: string): string {
  return message.replace(
    STAGE_ID_PATTERN,
    (_match, stage: StageName) => `「${STAGE_LABELS[stage]}」`,
  );
}

export const STAGE_STATE_LABELS: Record<StageState, string> = {
  success: "成功",
  failed: "失敗",
  stale: "已過期",
  not_run: "未執行",
};

export const MESSAGE_SOURCE_LABELS: Record<MessageSource, string> = {
  ais: "AIS",
  rf: "RF 偵測",
  heartbeat: "感測站心跳",
};

export const STATION_HEALTH_LABELS: Record<StationHealth, string> = {
  healthy: "正常",
  degraded: "降級",
  offline: "離線",
};

export const REPORTED_STATUS_LABELS: Record<ReportedStationStatus, string> = {
  online: "連線",
  degraded: "降級",
  offline: "離線",
};

export const RECONCILIATION_STATUS_LABELS: Record<ReconciliationStatus, string> = {
  matched: "一致",
  mismatched: "不一致",
  no_ground_truth: "找不到對帳檔",
};

/** 一律以 UTC 顯示，避免操作員的瀏覽器時區造成時間判讀不一致 */
export function formatTime(value: string): string {
  const time = new Date(value);
  if (Number.isNaN(time.getTime())) {
    return value;
  }
  return `${time.toISOString().slice(0, 19).replace("T", " ")} UTC`;
}
