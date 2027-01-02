import { act, fireEvent, render, screen } from "@testing-library/react";
import L from "leaflet";
import { StrictMode, type ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Detection, EventSummary, TrackPoint, Vessel } from "../../api/types";
import { INITIAL_VIEW, TILE_ERROR_LIMIT, TILE_SOURCE, TILE_TIMEOUT_MS } from "./config";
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

/** 讓指定數量的不同圖磚載入失敗 */
function failTiles(amount: number): void {
  const elements = Array.from(document.querySelectorAll("img.leaflet-tile")).slice(0, amount);
  if (elements.length < amount) {
    throw new Error("圖磚不足");
  }
  for (const element of elements) {
    fireEvent.error(element);
  }
}

const goOffline = () => failTiles(TILE_ERROR_LIMIT);

/** 底圖來源標示的純文字。開發者的 .env.local 可改用其他來源，測試不可寫死服務名稱 */
function tileCredit(): string {
  const element = document.createElement("span");
  element.innerHTML = TILE_SOURCE.attribution;
  return element.textContent ?? "";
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

  it("尚未成功時一、兩次圖磚錯誤仍保留底圖，第三次才改用座標格線", () => {
    const { queryByText } = render(<SituationMap {...props} />);
    const [first, second, third] = document.querySelectorAll("img.leaflet-tile");
    fireEvent.error(first);
    fireEvent.error(second);
    expect(queryByText("無法載入圖磚，已改用座標格線")).toBeNull();
    expect(screen.queryByRole("button", { name: "重試載入底圖" })).toBeNull();
    expect(count(".map-grid-line")).toBe(0);
    expect(count("img.leaflet-tile")).toBeGreaterThan(0);
    fireEvent.error(third);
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
    goOffline();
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
    expect(attribution()).toContain(tileCredit());

    goOffline();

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
    // src/test/setup.ts 設定 window.L_DISABLE_3D = true，Leaflet 以 top/left 定位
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

  const neighbour: Vessel = { ...vessel, mmsi: "416000002", lat: 24.8 };

  it("重新載入沿用船舶標記元素並保留焦點，更新位置、航向、標題與選取狀態", () => {
    const view = { ...props, selectedMmsi: vessel.mmsi };
    const { rerender } = render(<SituationMap {...view} />);
    const element = marker(vessel.mmsi);
    const before = element.style.top;
    element.focus();
    rerender(
      <SituationMap
        {...view}
        vessels={[{ ...vessel, ship_type: "tanker", lat: 24.9, cog: 180 }]}
      />,
    );
    expect(marker(vessel.mmsi)).toBe(element);
    expect(document.activeElement).toBe(element);
    expect(element.title).toContain("tanker");
    expect(element.style.top).not.toBe(before);
    expect(element.querySelector<HTMLElement>(".map-shape-vessel")?.style.transform).toBe(
      "rotate(180deg)",
    );
    expect(element.classList.contains("is-selected")).toBe(true);
    expect(element.getAttribute("aria-current")).toBe("true");
  });

  it("取得焦點的船舶從資料消失時移除標記，焦點改到地圖", () => {
    const view = render(<SituationMap {...props} vessels={[vessel, neighbour]} />);
    marker(vessel.mmsi).focus();
    view.rerender(<SituationMap {...props} vessels={[neighbour]} />);
    expect(marker(vessel.mmsi)).toBeNull();
    expect(count(".map-shape-vessel")).toBe(1);
    expect(document.activeElement).toBe(view.getByRole("region", { name: "海域態勢圖" }));
  });

  it("新增的船舶出現在地圖上，原有標記不重建", () => {
    const { rerender } = render(<SituationMap {...props} />);
    const element = marker(vessel.mmsi);
    rerender(<SituationMap {...props} vessels={[vessel, neighbour]} />);
    expect(count(".map-shape-vessel")).toBe(2);
    expect(marker(neighbour.mmsi)).not.toBeNull();
    expect(marker(vessel.mmsi)).toBe(element);
  });

  it("重新載入後原船舶標記仍可用 Enter 選取", () => {
    const onSelectVessel = vi.fn();
    const view = { ...props, onSelectVessel };
    const { rerender } = render(<SituationMap {...view} />);
    const element = marker(vessel.mmsi);
    rerender(<SituationMap {...view} vessels={[{ ...vessel, lat: 24.9 }]} />);
    fireEvent.keyDown(element, { key: "Enter", keyCode: 13 });
    expect(onSelectVessel.mock.calls).toEqual([[vessel.mmsi]]);
  });

  it("船舶圖層隱藏時更新與移除，重新開啟後呈現新內容並保留選取狀態", () => {
    const view = { ...props, vessels: [vessel, neighbour], selectedMmsi: vessel.mmsi };
    const hidden = { ...props.visibility, vessels: false };
    const { rerender } = render(<SituationMap {...view} />);
    rerender(<SituationMap {...view} visibility={hidden} />);
    const reloaded: Vessel[] = [{ ...vessel, ship_type: "tanker", cog: 180 }];
    rerender(<SituationMap {...view} visibility={hidden} vessels={reloaded} />);
    rerender(<SituationMap {...view} vessels={reloaded} />);
    const element = marker(vessel.mmsi);
    expect(element.title).toContain("tanker");
    expect(element.querySelector<HTMLElement>(".map-shape-vessel")?.style.transform).toBe(
      "rotate(180deg)",
    );
    expect(element.classList.contains("is-selected")).toBe(true);
    expect(marker(neighbour.mmsi)).toBeNull();
    expect(count(".map-shape-vessel")).toBe(1);
  });

  it.each([
    ["相鄰船舶", () => marker(neighbour.mmsi)],
    ["地圖外的控制項", () => screen.getByRole("button", { name: "外部按鈕" })],
  ])("其他船舶消失時，停在%s的焦點不移動", (_, target) => {
    const tree = (vessels: Vessel[]) => (
      <>
        <button type="button">外部按鈕</button>
        <SituationMap {...props} vessels={vessels} />
      </>
    );
    const { rerender } = render(tree([vessel, neighbour]));
    const element = target();
    element.focus();
    rerender(tree([neighbour]));
    expect(marker(vessel.mmsi)).toBeNull();
    expect(document.activeElement).toBe(element);
  });

  function renderCapturingMap() {
    const create = vi.spyOn(L, "map");
    const view = render(<SituationMap {...props} />);
    return { ...view, map: create.mock.results[0].value as L.Map };
  }

  it("縮放動畫途中卸載不拋出錯誤", () => {
    vi.useFakeTimers();
    const { map, unmount } = renderCapturingMap();
    // src/test/setup.ts 設定 window.L_DISABLE_3D = true，按鈕縮放不會走動畫，直接呼叫內部方法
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
    goOffline();
    fireEvent.keyDown(document.querySelector('[title*="evt-1"]') as Element, {
      key: "Enter",
      keyCode: 13,
    });
    expect(onSelectEvent).toHaveBeenCalledWith("evt-1");
  });

  describe("重試載入底圖", () => {
    const FALLBACK = "無法載入圖磚，已改用座標格線";
    const RETRYING = "正在重新載入底圖…";

    const retryButton = () => screen.queryByRole("button", { name: "重試載入底圖" });
    const click = () => fireEvent.click(retryButton() as HTMLElement);
    const status = () => screen.getByRole("status").textContent;
    const mapRegion = () => screen.getByRole("region", { name: "海域態勢圖" });

    function renderOffline() {
      const create = vi.spyOn(L, "map");
      const view = render(<SituationMap {...props} events={[event]} />);
      goOffline();
      return { ...view, map: create.mock.results[0].value as L.Map };
    }

    it("按鈕位於狀態訊息旁，載入中保留格線且以 aria-disabled 呈現", () => {
      renderOffline();
      expect(status()).toBe(FALLBACK);
      expect(screen.getByRole("status").contains(retryButton())).toBe(false);
      expect(retryButton()?.getAttribute("aria-disabled")).toBe("false");

      click();

      expect(status()).toBe(RETRYING);
      expect(retryButton()?.getAttribute("aria-disabled")).toBe("true");
      expect(retryButton()?.hasAttribute("disabled")).toBe(false);
      expect(count(".map-grid-line")).toBeGreaterThan(0);
      expect(count("img.leaflet-tile")).toBeGreaterThan(0);
    });

    it("成功後移除格線與通知，標記、視角與縮放上下限不變", () => {
      vi.useFakeTimers();
      const { map } = renderOffline();
      map.setView([25, 122], 11, { animate: false });
      const view = () => [map.getCenter(), map.getZoom(), map.getMinZoom(), map.getMaxZoom()];
      const markers = () => Array.from(document.querySelectorAll(".map-shape"));
      const before = view();
      const shown = markers();

      click();
      expect(view()).toEqual(before);
      fireEvent.load(tile());

      expect(status()).toBe("");
      expect(retryButton()).toBeNull();
      expect(count(".map-grid-line")).toBe(0);
      expect(count(".map-grid-label")).toBe(0);
      expect(view()).toEqual(before);
      expect(shown.length).toBeGreaterThan(0);
      expect(markers()).toEqual(shown);
      expect(document.querySelector(".leaflet-control-attribution")?.textContent).toContain(
        tileCredit(),
      );
      // 移動地圖不會讓格線回來，之後的錯誤與逾時也忽略
      map.panBy([100, 0], { animate: false });
      failTiles(TILE_ERROR_LIMIT);
      act(() => {
        vi.advanceTimersByTime(TILE_TIMEOUT_MS);
      });
      expect(count(".map-grid-line")).toBe(0);
      expect(status()).toBe("");
    });

    it.each([
      ["圖磚錯誤", () => goOffline()],
      [
        "逾時",
        () => {
          act(() => {
            vi.advanceTimersByTime(TILE_TIMEOUT_MS);
          });
        },
      ],
    ])("因%s再次失敗時回到降級提示，可再重試", (_, fail) => {
      vi.useFakeTimers();
      renderOffline();
      const gridLines = count(".map-grid-line");

      click();
      fail();

      expect(status()).toBe(FALLBACK);
      expect(retryButton()?.getAttribute("aria-disabled")).toBe("false");
      expect(count("img.leaflet-tile")).toBe(0);
      expect(count(".map-grid-line")).toBe(gridLines);

      click();
      expect(status()).toBe(RETRYING);
      fireEvent.load(tile());
      expect(status()).toBe("");
      expect(count(".map-grid-line")).toBe(0);
    });

    it("連續點擊只開始一次嘗試", () => {
      renderOffline();
      const createLayer = vi.spyOn(L, "tileLayer");
      click();
      click();
      click();
      expect(createLayer).toHaveBeenCalledTimes(1);
    });

    it("載入中與失敗後焦點留在按鈕，成功後移到地圖", () => {
      renderOffline();
      retryButton()?.focus();
      click();
      expect(document.activeElement).toBe(retryButton());
      goOffline();
      expect(document.activeElement).toBe(retryButton());
      click();
      fireEvent.load(tile());
      expect(document.activeElement).toBe(mapRegion());
    });

    it("焦點已移到別處時，成功後不搶走焦點", () => {
      renderOffline();
      retryButton()?.focus();
      click();
      const zoomIn = screen.getByRole("button", { name: "放大" });
      zoomIn.focus();
      fireEvent.load(tile());
      expect(document.activeElement).toBe(zoomIn);
    });

    it("載入中卸載不留計時器，也不拋出錯誤", () => {
      vi.useFakeTimers();
      const errors = vi.spyOn(console, "error");
      const { unmount } = renderOffline();
      // 先讓首次載入時 Leaflet 自己排的平移節流計時器跑完，之後只剩本次重試的計時器
      act(() => {
        vi.advanceTimersByTime(1000);
      });
      expect(vi.getTimerCount()).toBe(0);
      click();
      expect(vi.getTimerCount()).toBe(1);
      const pending = tile();
      unmount();
      expect(vi.getTimerCount()).toBe(0);
      expect(() => {
        fireEvent.load(pending);
        fireEvent.error(pending);
        vi.advanceTimersByTime(TILE_TIMEOUT_MS);
      }).not.toThrow();
      expect(errors).not.toHaveBeenCalled();
    });
  });
});
