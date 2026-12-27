import type { EventType, TrendBucket } from "../../api/types";

/** 色盲友善的 Okabe-Ito 配色；物件順序即堆疊（由下而上）與圖例順序 */
export const TYPE_COLORS: Record<EventType, string> = {
  dark_target: "#D55E00",
  ais_gap: "#0072B2",
  implausible_jump: "#009E73",
  station_degraded: "#CC79A7",
};

/** 計數軸最多切成幾段（經驗值：此高度下刻度不致擁擠） */
const MAX_TICK_STEPS = 4;

export interface Segment {
  type: EventType;
  count: number;
  /** 由繪圖區頂端起算 */
  y: number;
  height: number;
}

export interface TrendLayout {
  /** 時段內實際出現的類型；未出現者不列出，避免系統從未偵測的類型看似實測為零 */
  types: EventType[];
  totals: Partial<Record<EventType, number>>;
  axisMax: number;
  ticks: number[];
  /** 與輸入的時間桶一一對應 */
  bars: Segment[][];
}

export function layoutTrend(buckets: TrendBucket[], plotHeight: number): TrendLayout {
  const totals: Partial<Record<EventType, number>> = {};
  const types = (Object.keys(TYPE_COLORS) as EventType[]).filter((type) => {
    const total = buckets.reduce((sum, bucket) => sum + bucket.counts[type], 0);
    totals[type] = total;
    return total > 0;
  });
  const peak = Math.max(
    0,
    ...buckets.map((bucket) => types.reduce((sum, type) => sum + bucket.counts[type], 0)),
  );
  // 事件數為整數，刻度間距至少為 1，全零時段也不會除以零
  const step = Math.max(1, Math.ceil(peak / MAX_TICK_STEPS));
  const axisMax = step * Math.max(1, Math.ceil(peak / step));
  const ticks = Array.from({ length: axisMax / step + 1 }, (_, index) => index * step);

  const bars = buckets.map((bucket) => {
    let top = plotHeight;
    return types
      .filter((type) => bucket.counts[type] > 0)
      .map((type) => {
        const count = bucket.counts[type];
        const height = (count / axisMax) * plotHeight;
        top -= height;
        return { type, count, y: top, height };
      });
  });

  return { types, totals, axisMax, ticks, bars };
}
