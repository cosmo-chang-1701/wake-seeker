import { act, fireEvent, render } from "@testing-library/react";
import L from "leaflet";
import { StrictMode, type ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Detection, EventSummary, TrackPoint, Vessel } from "../../api/types";
import { TILE_TIMEOUT_MS } from "./config";
import { MapLegend } from "./MapLegend";
import { SituationMap } from "./SituationMap";

const HOSTILE = "<img src=x onerror=alert(1)>";

const vessel: Vessel = {
  mmsi: "416000001",
  ship_type: HOSTILE,
  last_raw_id: "raw-1",
  batch_id: "batch-1",
  last_event_time: "2026-01-01T00:00:00Z",
  lat: 24.7,
  lon: 122.3,
  sog: 8,
  cog: 90,
};

const detection: Detection = {
  raw_id: "raw-2",
  detection_id: HOSTILE,
  station_id: HOSTILE,
  event_time: "2026-01-01T00:00:00Z",
  lat: 24.71,
  lon: 122.31,
  position_uncertainty_m: 300,
  signal_strength_dbm: -60,
  freq_mhz: 162,
  fingerprint_id: HOSTILE,
  late_arrival: false,
  clock_offset_ms: 0,
  correlation_status: "unmatched",
  mmsi: null,
  confidence: null,
  confidence_level: null,
};

const event: EventSummary = {
  event_id: "evt-1",
  batch_id: "batch-1",
  event_type: "dark_target",
  status: "pending",
  mmsi: null,
  started_at: "2026-01-01T00:00:00Z",
  ended_at: "2026-01-01T00:01:00Z",
  lat: 24.7,
  lon: 122.3,
  position_uncertainty_m: 300,
  confidence: null,
  detected_at: "2026-01-01T00:02:00Z",
  is_current: true,
};

function point(offset: number, segmentBreak: boolean): TrackPoint {
  return {
    raw_id: `raw-t${offset}`,
    event_time: "2026-01-01T00:00:00Z",
    lat: 24.7 + offset / 100,
    lon: 122.3 + offset / 100,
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

const props: ComponentProps<typeof SituationMap> = {
  vessels: [vessel],
  track: [point(0, false), point(1, false), point(2, true), point(3, true), point(4, false)],
  detections: [detection],
  events: [],
  visibility: { vessels: true, track: true, detections: true, events: true },
  readyToFit: true,
  selectedMmsi: null,
  selectedEventId: null,
  onSelectVessel: () => {},
  onSelectEvent: () => {},
};

const count = (selector: string) => document.querySelectorAll(selector).length;

function tile(): Element {
  const element = document.querySelector("img.leaflet-tile");
  if (element === null) {
    throw new Error("沒有圖磚");
  }
  return element;
}

beforeEach(() => {
  // jsdom 沒有版面配置，給定尺寸 Leaflet 才會要求圖磚與繪製向量
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(800);
  vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(600);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("SituationMap", () => {
  it("依 segment_break 分成兩條線與一個孤立點", () => {
    render(<SituationMap {...props} />);
    expect(count(".map-track-line")).toBe(2);
    expect(count(".map-track-point")).toBe(1);
  });

  it("關閉圖層移除項目，重新開啟即復原", () => {
    const { rerender } = render(<SituationMap {...props} />);
    const shown = () => [
      count(".map-shape-vessel"),
      count(".map-track-line"),
      count(".map-detection"),
    ];
    expect(shown()).toEqual([1, 2, 1]);
    rerender(
      <SituationMap
        {...props}
        visibility={{ vessels: false, track: false, detections: false, events: false }}
      />,
    );
    expect(shown()).toEqual([0, 0, 0]);
    rerender(<SituationMap {...props} />);
    expect(shown()).toEqual([1, 2, 1]);
  });

  it("尚未成功就發生圖磚錯誤時改用座標格線", () => {
    const { queryByText } = render(<SituationMap {...props} />);
    expect(queryByText("無法載入圖磚，已改用座標格線")).toBeNull();
    fireEvent.error(tile());
    expect(queryByText("無法載入圖磚，已改用座標格線")).not.toBeNull();
    expect(count("img.leaflet-tile")).toBe(0);
    expect(count(".map-grid-line")).toBeGreaterThan(0);
    expect(count(".map-grid-label")).toBeGreaterThan(0);
    expect(count(".map-detection")).toBe(1);
  });

  it("成功載入後的圖磚錯誤與逾時都忽略", () => {
    vi.useFakeTimers();
    const { queryByText } = render(<SituationMap {...props} />);
    const [first, second] = document.querySelectorAll("img.leaflet-tile");
    fireEvent.load(first);
    fireEvent.error(second);
    act(() => {
      vi.advanceTimersByTime(TILE_TIMEOUT_MS);
    });
    expect(queryByText("無法載入圖磚，已改用座標格線")).toBeNull();
    expect(count(".map-grid-line")).toBe(0);
    expect(count("img.leaflet-tile")).toBeGreaterThan(0);
  });

  it("逾時仍無任何圖磚時改用座標格線", () => {
    vi.useFakeTimers();
    const { queryByText } = render(<SituationMap {...props} />);
    act(() => {
      vi.advanceTimersByTime(TILE_TIMEOUT_MS);
    });
    expect(queryByText("無法載入圖磚，已改用座標格線")).not.toBeNull();
  });

  it("上傳文字只以文字呈現，不產生元素", () => {
    render(<SituationMap {...props} />);
    fireEvent.mouseOver(document.querySelector(".map-detection") as Element);
    const tooltip = document.querySelector(".leaflet-tooltip");
    expect(tooltip?.textContent).toContain(HOSTILE);
    expect(tooltip?.querySelector("img")).toBeNull();
    expect(document.querySelector(".map-marker")?.getAttribute("title")).toContain(HOSTILE);
    expect(count("img[onerror], img[src='x']")).toBe(0);
  });

  it("StrictMode 掛載與卸載不留錯誤，也不會有第二個地圖", () => {
    const errors = vi.spyOn(console, "error");
    const { unmount } = render(
      <StrictMode>
        <SituationMap {...props} />
      </StrictMode>,
    );
    expect(count(".leaflet-map-pane")).toBe(1);
    expect(count(".map-shape-vessel")).toBe(1);
    expect(count(".map-track-line")).toBe(2);
    unmount();
    expect(count(".leaflet-map-pane")).toBe(0);
    expect(errors).not.toHaveBeenCalled();
  });

  it("尚未關聯的偵測與未配對分開呈現，圖例亦列出", () => {
    const { getByText } = render(
      <>
        <SituationMap
          {...props}
          detections={[detection, { ...detection, raw_id: "raw-3", correlation_status: null }]}
        />
        <MapLegend />
      </>,
    );
    expect(count(".map-detection-unmatched")).toBe(1);
    const pending = document.querySelector(".map-detection-pending") as Element;
    expect(pending.getAttribute("stroke-dasharray")).toBe("2 3");
    fireEvent.mouseOver(pending);
    const tooltip = document.querySelector(".leaflet-tooltip");
    expect(tooltip?.textContent).toContain("尚未關聯");
    expect(tooltip?.textContent).not.toContain("未配對");
    expect(getByText("RF 偵測（尚未關聯，虛線）")).toBeDefined();
  });

  it("格線模式下縮放有上限，最大層級仍看得到格線", () => {
    render(<SituationMap {...props} />);
    fireEvent.error(tile());
    const zoomIn = document.querySelector(".leaflet-control-zoom-in") as HTMLElement;
    for (let clicks = 0; clicks < 25; clicks += 1) {
      fireEvent.click(zoomIn);
    }
    expect(zoomIn.classList.contains("leaflet-disabled")).toBe(true);
    expect(count(".map-grid-line")).toBeGreaterThan(1);
    expect(count(".map-grid-label")).toBeGreaterThan(1);
  });

  it("視角只依資料調整一次，重新整理不再調整", () => {
    const fit = vi.spyOn(L.Map.prototype, "fitBounds");
    const { rerender } = render(<SituationMap {...props} />);
    expect(fit).toHaveBeenCalledTimes(1);
    rerender(<SituationMap {...props} readyToFit={false} />);
    rerender(<SituationMap {...props} vessels={[{ ...vessel, lat: 25 }]} events={[event]} />);
    expect(fit).toHaveBeenCalledTimes(1);
  });

  it("首次載入沒有任何位置時，重試取得資料後才調整視角", () => {
    const fit = vi.spyOn(L.Map.prototype, "fitBounds");
    const empty = { ...props, vessels: [], detections: [], events: [] };
    const { rerender } = render(<SituationMap {...empty} />);
    expect(fit).not.toHaveBeenCalled();
    rerender(<SituationMap {...empty} readyToFit={false} />);
    rerender(<SituationMap {...empty} events={[event]} />);
    expect(fit).toHaveBeenCalledTimes(1);
  });

  it("改用座標格線後仍可選取事件", () => {
    const onSelectEvent = vi.fn();
    render(<SituationMap {...props} events={[event]} onSelectEvent={onSelectEvent} />);
    fireEvent.error(tile());
    fireEvent.keyDown(document.querySelector('[title*="evt-1"]') as Element, {
      key: "Enter",
      keyCode: 13,
    });
    expect(onSelectEvent).toHaveBeenCalledWith("evt-1");
  });
});
