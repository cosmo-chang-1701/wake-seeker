import { formatTime } from "../../labels";

export const MISSING = "無";

export function formatOptionalTime(value: string | null): string {
  return value === null ? MISSING : formatTime(value);
}

/** 信心值與機率取三位小數，降低四捨五入後看似跨越分級門檻的情形 */
export function formatScore(value: number | null): string {
  return value === null ? MISSING : value.toFixed(3);
}

export function formatNumber(value: number | null, unit: string): string {
  if (value === null) {
    return MISSING;
  }
  return `${value.toLocaleString("zh-TW", { maximumFractionDigits: 1 })} ${unit}`;
}

export function formatPosition(lat: number | null, lon: number | null): string {
  return lat === null || lon === null ? MISSING : `${lat.toFixed(5)}, ${lon.toFixed(5)}`;
}
