import { describe, expect, it } from "vitest";

import type { EventSummary, TrackPoint } from "../../api/types";
import { describeEvents } from "./eventLayers";
import { formatLatitude, formatLongitude, gridPositions, gridStep } from "./grid";
import { INITIAL_TILE_STATE, nextTileState, type TileSignal } from "./tileStatus";
import { trackSegments } from "./track";

function point(lat: number, segmentBreak: boolean): TrackPoint {
  return {
    raw_id: `raw-${lat}`,
    event_time: "2026-01-01T00:00:00Z",
    lat,
    lon: 122,
    sog: 8,
    cog: 90,
    station_id: "station-1",
    late_arrival: false,
    clock_offset_ms: 0,
    is_gap: null,
    is_jump: null,
    segment_break: segmentBreak,
  };
}

describe("軌跡分段", () => {
  it("只在 segment_break 處斷線，孤立點自成一段", () => {
    const points = [point(1, false), point(2, false), point(3, true), point(4, true), point(5, false)];
    expect(trackSegments(points).map((segment) => segment.map(([lat]) => lat))).toEqual([
      [1, 2],
      [3],
      [4, 5],
    ]);
  });

  it("沒有點時沒有線段；第一點標記斷線不產生空段", () => {
    expect(trackSegments([])).toEqual([]);
    expect(trackSegments([point(1, true)])).toEqual([[[1, 122]]]);
  });
});

describe("事件圖層描述", () => {
  const event: EventSummary = {
    event_id: "evt-1",
    batch_id: "batch-1",
    event_type: "dark_target",
    status: "pending",
    mmsi: null,
    station_id: null,
    started_at: "2026-01-01T00:00:00Z",
    ended_at: "2026-01-01T00:01:00Z",
    lat: 24,
    lon: 122,
    position_uncertainty_m: 300,
    confidence: null,
    detected_at: "2026-01-01T00:02:00Z",
    is_current: true,
  };

  it("僅 dark_target 有不確定範圍，各類型形狀不同", () => {
    const items = describeEvents(
      (["dark_target", "ais_gap", "implausible_jump", "station_degraded"] as const).map(
        (event_type) => ({ ...event, event_type }),
      ),
    );
    expect(items.map((item) => item.uncertaintyRadiusM)).toEqual([300, null, null, null]);
    expect(new Set(items.map((item) => item.shape)).size).toBe(4);
  });

  it("標記標題在有感測站時包含感測站編號", () => {
    const [station, other] = describeEvents([
      { ...event, event_type: "station_degraded", station_id: "station-7" },
      { ...event, event_id: "evt-2", lat: 25 },
    ]);
    expect(station.title).toBe(
      "感測站異常事件，待確認，感測站 station-7，2026-01-01 00:00:00 UTC，evt-1",
    );
    expect(other.title).toBe("無 AIS 目標事件，待確認，2026-01-01 00:00:00 UTC，evt-2");
  });

  it("沒有位置的事件不產生圖層項目，也不佔用重合事件的偏移", () => {
    const items = describeEvents([event, { ...event, event_id: "evt-2", lat: null, lon: null }]);
    expect(items.map((item) => [item.eventId, item.position, item.offset])).toEqual([
      ["evt-1", [24, 122], [0, 0]],
    ]);
  });

  const at = (count: number) =>
    Array.from({ length: count }, (_, index) => ({
      ...event,
      event_id: `evt-${String(index).padStart(2, "0")}`,
    }));
  const offsets = (events: EventSummary[]) =>
    new Map(describeEvents(events).map((item) => [item.eventId, item.offset]));
  const distances = (points: [number, number][]) =>
    points.flatMap(([x, y], index) =>
      points.slice(index + 1).map(([otherX, otherY]) => Math.hypot(x - otherX, y - otherY)),
    );

  it("同一點的事件散開且互不遮蓋，順序與輸入無關；單一事件不偏移", () => {
    const three = at(3);
    const result = offsets(three);
    expect(Math.min(...distances([...result.values()]))).toBeGreaterThanOrEqual(20);
    expect(offsets([three[2], three[0], three[1]])).toEqual(result);
    expect(offsets([event]).get("evt-1")).toEqual([0, 0]);
    // 僅座標完全相同才視為同一點
    const apart = offsets([three[0], { ...three[1], lat: 24.000001 }]);
    expect([...apart.values()]).toEqual([
      [0, 0],
      [0, 0],
    ]);
  });

  it("圈數容量內互不遮蓋，超量時位置仍相異且半徑不超過 80 px", () => {
    expect(Math.min(...distances([...offsets(at(36)).values()]))).toBeGreaterThanOrEqual(20);
    for (const count of [50, 200]) {
      const points = [...offsets(at(count)).values()];
      expect(Math.min(...distances(points))).toBeGreaterThan(1);
      expect(Math.max(...points.map(([x, y]) => Math.hypot(x, y)))).toBeLessThanOrEqual(80);
    }
    expect(offsets([...at(50)].reverse())).toEqual(offsets(at(50)));
  });
});

describe("圖磚降級判斷", () => {
  const after = (...signals: TileSignal[]) =>
    signals.reduce(nextTileState, INITIAL_TILE_STATE).status;

  it("尚未成功時一、兩次錯誤仍繼續等待，第三次才降級", () => {
    expect(after("error")).toBe("waiting");
    expect(after("error", "error")).toBe("waiting");
    expect(after("error", "error", "error")).toBe("fallback");
  });

  it("逾時即降級，不必累積錯誤", () => {
    expect(after("timeout")).toBe("fallback");
    expect(after("error", "error", "timeout")).toBe("fallback");
  });

  it("成功過之後的錯誤與逾時都忽略", () => {
    expect(after("error", "error", "load")).toBe("online");
    expect(after("load", "error", "error", "error", "timeout")).toBe("online");
  });

  it("降級後同一次嘗試不再改變", () => {
    expect(after("timeout", "load")).toBe("fallback");
  });
});

describe("格線位置", () => {
  it("依範圍選間距並列出整數倍位置", () => {
    expect(gridStep(1.2)).toBe(0.2);
    expect(gridPositions(121.9, 122.5, 0.2)).toEqual([122, 122.2, 122.4]);
    expect(formatLatitude(-1.5)).toBe("1.5°S");
    expect(formatLongitude(190)).toBe("170°W");
    expect(formatLongitude(122.3)).toBe("122.3°E");
  });

  it("最大縮放下的小範圍仍有多條格線且不失精度", () => {
    const step = gridStep(0.0015);
    expect(step).toBe(0.0002);
    expect(gridPositions(122.3001, 122.3009, step)).toEqual([122.3002, 122.3004, 122.3006, 122.3008]);
    expect(formatLongitude(122.3002)).toBe("122.3002°E");
  });
});
