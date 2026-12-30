import type { Detection } from "../../api/types";

export type DetectionState = "matched" | "unmatched" | "pending";

interface DetectionStyle {
  label: string;
  legend: string;
  color: string;
  fillOpacity: number;
  dashArray?: string;
}

/** 以實心、空心、虛線區分，不只靠顏色 */
export const DETECTION_STATES: Record<DetectionState, DetectionStyle> = {
  matched: { label: "已配對", legend: "已配對，實心", color: "#2f6f4f", fillOpacity: 0.8 },
  unmatched: { label: "未配對", legend: "未配對，空心", color: "#a84300", fillOpacity: 0 },
  pending: {
    label: "尚未關聯",
    legend: "尚未關聯，虛線",
    color: "#5f6b76",
    fillOpacity: 0,
    dashArray: "2 3",
  },
};

/** null 代表關聯階段尚未處理，不可當成「查過而沒有配對」 */
export function detectionState(status: Detection["correlation_status"]): DetectionState {
  return status ?? "pending";
}

/** 地圖提示框與表格共用，兩處的說法才會一致 */
export function correlationResult({ correlation_status, mmsi }: Detection): string {
  const state = detectionState(correlation_status);
  const { label } = DETECTION_STATES[state];
  return state === "matched" ? `${label} MMSI ${mmsi ?? "不明"}` : label;
}
