/** 經緯線間距候選值（度） */
const STEPS = [0.0001, 0.0002, 0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 30, 45, 90];
/** 經驗值：單一方向超過約 8 條線時標籤會互相擠壓 */
const MAX_LINES = 8;

export function gridStep(spanDegrees: number): number {
  return STEPS.find((step) => spanDegrees / step <= MAX_LINES) ?? STEPS[STEPS.length - 1];
}

/** 最細間距為 0.0001 度，需保留 4 位小數 */
const DECIMALS = 4;

/** 回傳範圍內所有 step 整數倍的位置 */
export function gridPositions(min: number, max: number, step: number): number[] {
  const positions: number[] = [];
  for (let index = Math.ceil(min / step); index * step <= max; index += 1) {
    // 消除浮點誤差，否則標籤會出現一長串小數
    positions.push(Number((index * step).toFixed(DECIMALS)));
  }
  return positions;
}

export function formatLatitude(value: number): string {
  return `${Math.abs(value)}°${value < 0 ? "S" : "N"}`;
}

export function formatLongitude(value: number): string {
  // 縮到很小時視野會超過 ±180 度，標籤需換回一般經度
  const wrapped = Number(((((value + 180) % 360) + 360) % 360 - 180).toFixed(DECIMALS));
  return `${Math.abs(wrapped)}°${wrapped < 0 ? "W" : "E"}`;
}
