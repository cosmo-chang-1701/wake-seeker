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
  title: string;
  /** 僅無 AIS 目標需要畫出位置不確定範圍，單位公尺 */
  uncertaintyRadiusM: number | null;
}

export function describeEvents(events: EventSummary[]): EventLayerItem[] {
  return events.map((event) => ({
    eventId: event.event_id,
    eventType: event.event_type,
    shape: EVENT_SHAPES[event.event_type],
    position: [event.lat, event.lon],
    title: [
      `${EVENT_TYPE_LABELS[event.event_type]}事件`,
      EVENT_STATUS_LABELS[event.status],
      formatTime(event.started_at),
      event.event_id,
    ].join("，"),
    uncertaintyRadiusM: event.event_type === "dark_target" ? event.position_uncertainty_m : null,
  }));
}
