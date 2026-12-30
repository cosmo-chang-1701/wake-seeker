import { act, fireEvent, render, screen } from "@testing-library/react";
import L from "leaflet";
import { StrictMode, type ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Detection, EventSummary, TrackPoint, Vessel } from "../../api/types";
import { INITIAL_VIEW, TILE_TIMEOUT_MS } from "./config";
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
  station_id: null,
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

  it("縮放按鈕使用中文名稱", () => {
    render(<SituationMap {...props} />);
    expect(screen.getByRole("button", { name: "放大" }).getAttribute("title")).toBe("放大");
    expect(screen.getByRole("button", { name: "縮小" }).getAttribute("title")).toBe("縮小");
    expect(screen.queryByRole("button", { name: /Zoom/ })).toBeNull();
    expect(count(".leaflet-control-zoom")).toBe(1);
  });

  it("合成資料標示在連線與離線格線下都存在", () => {
    render(<SituationMap {...props} />);
    const attribution = () =>
      document.querySelector(".leaflet-control-attribution")?.textContent;
    expect(attribution()).toContain("船舶、偵測與事件為合成資料");
    expect(attribution()).toContain("OpenStreetMap");

    fireEvent.error(tile());

    expect(count("img.leaflet-tile")).toBe(0);
    expect(attribution()).toContain("船舶、偵測與事件為合成資料");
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

  const marker = (eventId: string) =>
    document.querySelector(`[title*="${eventId}"]`) as HTMLElement;

  const stationEvent: EventSummary = {
    ...event,
    event_type: "station_degraded",
    station_id: "station-7",
    position_uncertainty_m: null,
  };
  const unpositioned: EventSummary = { ...stationEvent, event_id: "evt-9", lat: null, lon: null };

  it("只有無位置事件時不畫標記，也不移動地圖", () => {
    const create = vi.spyOn(L, "map");
    const fit = vi.spyOn(L.Map.prototype, "fitBounds");
    render(<SituationMap {...props} vessels={[]} detections={[]} track={[]} events={[unpositioned]} />);
    const map = create.mock.results[0].value as L.Map;
    expect(count(".map-marker")).toBe(0);
    expect(fit).not.toHaveBeenCalled();
    expect(map.getCenter()).toEqual(L.latLng(INITIAL_VIEW.center));
    expect(map.getZoom()).toBe(INITIAL_VIEW.zoom);
  });

  it("初始視角只依有位置的資料決定", () => {
    const fit = vi.spyOn(L.Map.prototype, "fitBounds");
    render(
      <SituationMap {...props} vessels={[]} detections={[]} events={[stationEvent, unpositioned]} />,
    );
    expect(fit).toHaveBeenCalledTimes(1);
    const bounds = fit.mock.calls[0][0] as L.LatLngBounds;
    expect(bounds.getSouthWest()).toEqual(L.latLng(24.7, 122.3));
    expect(bounds.getNorthEast()).toEqual(L.latLng(24.7, 122.3));
  });

  it("事件重新載入後失去位置時移除標記，焦點改到地圖", () => {
    const view = render(<SituationMap {...props} events={[stationEvent]} />);
    marker("evt-1").focus();
    view.rerender(
      <SituationMap {...props} events={[{ ...stationEvent, lat: null, lon: null }]} />,
    );
    expect(marker("evt-1")).toBeNull();
    expect(document.activeElement).toBe(view.getByRole("region", { name: "海域態勢圖" }));
  });

  it("同一位置的兩筆感測站事件偏移錯開，且都能以鍵盤開啟", () => {
    const onSelectEvent = vi.fn();
    render(
      <SituationMap
        {...props}
        events={[stationEvent, { ...stationEvent, event_id: "evt-2" }]}
        onSelectEvent={onSelectEvent}
      />,
    );
    const anchor = (id: string) => `${marker(id).style.marginLeft},${marker(id).style.marginTop}`;
    expect(anchor("evt-1")).not.toBe(anchor("evt-2"));
    for (const id of ["evt-1", "evt-2"]) {
      expect(marker(id).querySelector(".map-shape-hexagon")).not.toBeNull();
      fireEvent.keyDown(marker(id), { key: "Enter", keyCode: 13 });
    }
    expect(onSelectEvent.mock.calls.flat()).toEqual(["evt-1", "evt-2"]);
  });

  it("同一點的事件各自偏移圖示錨點，且都能以鍵盤開啟", () => {
    const onSelectEvent = vi.fn();
    const ids = ["evt-1", "evt-2", "evt-3"];
    render(
      <SituationMap
        {...props}
        events={ids.map((event_id) => ({ ...event, event_id }))}
        onSelectEvent={onSelectEvent}
      />,
    );
    const anchors = ids.map((id) => `${marker(id).style.marginLeft},${marker(id).style.marginTop}`);
    expect(new Set(anchors).size).toBe(3);
    for (const id of ids) {
      fireEvent.keyDown(marker(id), { key: "Enter", keyCode: 13 });
    }
    expect(onSelectEvent.mock.calls.flat()).toEqual(ids);
  });

  it("重新載入沿用同一個標記元素，並更新標題、形狀、位置與選取狀態", () => {
    const { rerender } = render(<SituationMap {...props} events={[event]} selectedEventId="evt-1" />);
    const element = marker("evt-1");
    // jsdom 沒有 3D 支援，Leaflet 以 top/left 定位
    const before = element.style.top;
    element.focus();
    rerender(
      <SituationMap
        {...props}
        events={[{ ...event, event_type: "ais_gap", status: "confirmed", lat: 24.9 }]}
        selectedEventId="evt-1"
      />,
    );
    expect(marker("evt-1")).toBe(element);
    expect(document.activeElement).toBe(element);
    expect(element.title).toContain("已確認");
    expect(element.querySelector(".map-shape-square")).not.toBeNull();
    expect(element.style.top).not.toBe(before);
    expect(element.classList.contains("is-selected")).toBe(true);
    expect(element.classList.contains("leaflet-interactive")).toBe(true);
    expect(count(".map-uncertainty")).toBe(0);
  });

  it("事件圖層關閉時重新載入不拋出錯誤，開啟後呈現新內容與選取狀態", () => {
    const view = { ...props, events: [event], selectedEventId: "evt-1" };
    const hidden = { ...props.visibility, events: false };
    const { rerender } = render(<SituationMap {...view} />);
    rerender(<SituationMap {...view} visibility={hidden} />);
    const reloaded: EventSummary[] = [{ ...event, event_type: "ais_gap", status: "confirmed" }];
    rerender(<SituationMap {...view} visibility={hidden} events={reloaded} />);
    // 隱藏中的事件從清單消失也要能處理
    rerender(<SituationMap {...view} visibility={hidden} events={[]} />);
    rerender(<SituationMap {...view} visibility={hidden} events={reloaded} />);
    rerender(<SituationMap {...view} visibility={hidden} events={[...reloaded]} />);
    rerender(<SituationMap {...view} events={reloaded} />);
    const element = marker("evt-1");
    expect(element.title).toContain("已確認");
    expect(element.querySelector(".map-shape-square")).not.toBeNull();
    expect(element.classList.contains("is-selected")).toBe(true);
  });

  it("曾顯示過的標記在圖層關閉時更新，開啟後呈現新內容", () => {
    const hidden = { ...props.visibility, events: false };
    const { rerender } = render(<SituationMap {...props} events={[event]} />);
    rerender(<SituationMap {...props} events={[event]} visibility={hidden} />);
    const reloaded: EventSummary[] = [{ ...event, status: "confirmed" }];
    rerender(<SituationMap {...props} events={reloaded} visibility={hidden} />);
    rerender(<SituationMap {...props} events={reloaded} />);
    expect(marker("evt-1").title).toContain("已確認");
  });

  function renderCapturingMap() {
    const create = vi.spyOn(L, "map");
    const view = render(<SituationMap {...props} />);
    return { ...view, map: create.mock.results[0].value as L.Map };
  }

  it("縮放動畫途中卸載不拋出錯誤", () => {
    vi.useFakeTimers();
    const { map, unmount } = renderCapturingMap();
    // jsdom 沒有 3D 支援，按鈕縮放不會走動畫，直接呼叫內部方法
    const internals = map as unknown as {
      _animateZoom: (center: L.LatLng, zoom: number, startAnim: boolean) => void;
    };
    internals._animateZoom(map.getCenter(), map.getZoom() + 1, true);
    unmount();
    expect(() => vi.advanceTimersByTime(300)).not.toThrow();
  });

  it("滾輪縮放尚未執行就卸載不拋出錯誤", () => {
    vi.useFakeTimers();
    const { map, unmount } = renderCapturingMap();
    fireEvent.wheel(map.getContainer(), { deltaY: -200 });
    unmount();
    expect(() => vi.advanceTimersByTime(50)).not.toThrow();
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
