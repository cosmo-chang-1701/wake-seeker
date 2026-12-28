import type { EventSummary, EventType } from "../../api/types";
import { EVENT_STATUS_LABELS, EVENT_TYPE_LABELS, formatTime } from "../../labels";

export type EventShape = "diamond" | "square" | "triangle" | "hexagon";

/** 形狀與顏色同時區分類型，色覺差異者也能辨識 */
export const EVENT_SHAPES: Record<EventType, EventShape> = {
  dark_target: "diamond",
  ais_gap: "square",
  implausible_jump: "triangle",
  station_degraded: "hexagon",
};

export interface EventLayerItem {
  eventId: string;
  eventType: EventType;
  shape: EventShape;
  position: [number, number];
  /** 圖示相對於實際位置的像素偏移 [向右, 向下]，座標重合時才非零 */
  offset: [number, number];
  title: string;
  /** 僅無 AIS 目標需要畫出位置不確定範圍，單位公尺 */
  uncertaintyRadiusM: number | null;
}

/* 以下為版面經驗值，單位像素 */
/** 同一圈相鄰圖示中心的最小距離，略大於 20 px 的圖示才不會互相遮蓋 */
const ICON_SPACING_PX = 20.5;
/** 每圈 12 個時第一圈半徑約 40 px */
const EVENTS_PER_RING = 12;
const RING_GAP_PX = 20.1;
/** 三圈的最外圈約 79.8 px，整組最大半徑不超過 80 px，偏移再大就看不出屬於哪個位置 */
const RING_COUNT = 3;

/** 第 index 個（共 count 個）重合事件的偏移；超過三圈容量後轉一個角度再疊放，可略有重疊 */
function ringOffset(index: number, count: number): [number, number] {
  if (count < 2) {
    return [0, 0];
  }
  const perRing = Math.min(count, EVENTS_PER_RING);
  const capacity = perRing * RING_COUNT;
  const ring = Math.floor(index / perRing) % RING_COUNT;
  const turn = Math.floor(index / capacity) / Math.ceil(count / capacity);
  const radius = ICON_SPACING_PX / (2 * Math.sin(Math.PI / perRing)) + ring * RING_GAP_PX;
  // 從正上方開始順時針排列
  const angle = ((index % perRing) + turn) * ((2 * Math.PI) / perRing) - Math.PI / 2;
  return [radius * Math.cos(angle), radius * Math.sin(angle)];
}

export type PositionedEvent = EventSummary & { lat: number; lon: number };

/** 沒有位置的事件不可畫在地圖上，也不可影響視角 */
export function hasPosition(event: EventSummary): event is PositionedEvent {
  return event.lat !== null && event.lon !== null;
}

/** 座標完全相同的事件依 event_id 分配偏移，重新載入或順序改變時位置不會洗牌 */
function coincidentOffsets(events: PositionedEvent[]): Map<string, [number, number]> {
  const groups = new Map<string, string[]>();
  for (const event of events) {
    const key = `${event.lat},${event.lon}`;
    const group = groups.get(key);
    if (group === undefined) {
      groups.set(key, [event.event_id]);
    } else {
      group.push(event.event_id);
    }
  }
  const offsets = new Map<string, [number, number]>();
  for (const group of groups.values()) {
    group.sort().forEach((eventId, index) => {
      offsets.set(eventId, ringOffset(index, group.length));
    });
  }
  return offsets;
}

export function describeEvents(events: EventSummary[]): EventLayerItem[] {
  const positioned = events.filter(hasPosition);
  const offsets = coincidentOffsets(positioned);
  return positioned.map((event) => ({
    eventId: event.event_id,
    eventType: event.event_type,
    shape: EVENT_SHAPES[event.event_type],
    position: [event.lat, event.lon],
    offset: offsets.get(event.event_id) ?? [0, 0],
    title: [
      `${EVENT_TYPE_LABELS[event.event_type]}事件`,
      EVENT_STATUS_LABELS[event.status],
      ...(event.station_id === null ? [] : [`感測站 ${event.station_id}`]),
      formatTime(event.started_at),
      event.event_id,
    ].join("，"),
    uncertaintyRadiusM: event.event_type === "dark_target" ? event.position_uncertainty_m : null,
  }));
}
