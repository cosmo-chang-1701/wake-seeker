import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import L from "leaflet";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  Detection,
  DispositionRequest,
  EventDetail,
  EventSummary,
  TrackPoint,
} from "../api/types";
import { DETECTION_LIMIT, INITIAL_VIEW } from "../components/map/config";
import { DispositionProvider } from "../dispositions";
import { RoleProvider } from "../role";
import { MapPage } from "./MapPage";

const summary: EventSummary = {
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

const detail: EventDetail = {
  ...summary,
  details: {
    kind: "dark_target",
    signal_strength_dbm: -60,
    threshold_dbm: -90,
    gate_m: 1500,
    candidate_count: 0,
    label: "unknown_target",
    probabilities: { known_vessel: 0.1, unknown_target: 0.8, noise: 0.1 },
    model_name: "rule-baseline",
    model_version: "1.0",
  },
  track_fragment: [],
  correlations: [],
  correlations_total: 0,
  data_version: 1,
  dispositions: [],
};

const vessel = {
  mmsi: "416000001",
  ship_type: "cargo",
  last_raw_id: "raw-1",
  batch_id: "batch-1",
  last_event_time: "2026-01-01T00:00:00Z",
  lat: 24.8,
  lon: 122.4,
  sog: 8,
  cog: 90,
};

const trackPoint: TrackPoint = {
  raw_id: "raw-1",
  event_time: "2026-01-01T00:00:00Z",
  lat: 24.8,
  lon: 122.4,
  sog: 8,
  cog: 90,
  station_id: "station-1",
  late_arrival: false,
  clock_offset_ms: 0,
  is_gap: null,
  is_jump: null,
  segment_break: false,
};

const detection: Detection = {
  raw_id: "raw-9",
  detection_id: "det-1",
  station_id: "station-1",
  event_time: "2026-01-01T00:00:00Z",
  lat: 24.71,
  lon: 122.31,
  position_uncertainty_m: 300,
  signal_strength_dbm: -60,
  freq_mhz: 162,
  fingerprint_id: null,
  late_arrival: false,
  clock_offset_ms: 0,
  correlation_status: "unmatched",
  mmsi: null,
  confidence: null,
  confidence_level: null,
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
}

const stationDetails: EventDetail["details"] = {
  kind: "station_degraded",
  duration_s: 900,
  abnormal_heartbeats: 6,
  offline_heartbeats: 2,
  min_heartbeats: 3,
  max_buffered_records: 48,
  recovered: true,
};

interface ServerOptions {
  failVessels?: boolean;
  /** 指定事件清單內容，且不回傳任何船舶 */
  eventItems?: EventSummary[];
  /** 指定後，第二次起的事件清單要等呼叫 releaseEvents 才回應 */
  reloadedEvents?: (current: EventSummary) => EventSummary[];
  /** 處置回覆狀態衝突，事件已由他處改為持續觀察 */
  conflict?: boolean;
  /** 船舶與軌跡點的實際總數，回應一律只附一筆 */
  vesselTotal?: number;
  trackTotal?: number;
}

function startServer(options: ServerOptions = {}) {
  const { failVessels = false, eventItems, reloadedEvents, conflict = false } = options;
  const { vesselTotal = eventItems === undefined ? 1 : 0, trackTotal = 1 } = options;
  let release = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  const server = {
    urls: [] as string[],
    posted: [] as DispositionRequest[],
    status: summary.status,
    releaseEvents: () => act(async () => release()),
  };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (init.method === "POST") {
      const body = JSON.parse(String(init.body)) as DispositionRequest;
      server.posted.push(body);
      if (conflict) {
        server.status = "monitoring";
        return json({ error: { code: "event_status_conflict", message: "conflict" } }, 409);
      }
      server.status = body.status;
      return json({
        event: { ...summary, status: body.status },
        disposition: {
          disposition_id: "dsp-1",
          event_id: "evt-1",
          previous_status: "pending",
          new_status: body.status,
          operator_role: body.operator_role,
          note: body.note,
          disposed_at: "2026-01-01T01:00:00Z",
          evidence_json: '{"version":1}',
          evidence_json_omitted: false,
          evidence_changed: false,
        },
      });
    }
    server.urls.push(url);
    if (url === "/api/vessels") {
      return failVessels
        ? json({ error: { code: "boom", message: "服務暫停" } }, 500)
        : json({ items: eventItems === undefined ? [vessel] : [], total: vesselTotal });
    }
    if (url.startsWith("/api/vessels/")) {
      return json({ mmsi: vessel.mmsi, points: [trackPoint], total: trackTotal });
    }
    if (url.startsWith("/api/detections")) {
      return json({ items: [], total: 1200 });
    }
    if (url.startsWith("/api/events/")) {
      const listed = eventItems?.find((item) => url.endsWith(`/${item.event_id}`));
      // 明細的判定依據須與事件類型一致
      const details = listed?.event_type === "station_degraded" ? stationDetails : detail.details;
      return json({ ...detail, ...listed, details, status: server.status });
    }
    const current = { ...summary, status: server.status };
    let items = eventItems ?? [current];
    if (reloadedEvents !== undefined && eventListRequests(server.urls).length > 1) {
      await held;
      items = reloadedEvents(current);
    }
    return json({ items, total: items.length });
  });
  return server;
}

function renderPage() {
  render(
    <RoleProvider>
      <DispositionProvider>
        <MapPage />
      </DispositionProvider>
    </RoleProvider>,
  );
}

const eventListRequests = (urls: string[]) => urls.filter((url) => url.startsWith("/api/events?"));

beforeEach(() => {
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(800);
  vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(600);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("態勢地圖頁", () => {
  const positioned: EventSummary = {
    ...summary,
    event_type: "station_degraded",
    station_id: "station-7",
    position_uncertainty_m: null,
  };
  const unpositioned: EventSummary = { ...positioned, event_id: "evt-2", lat: null, lon: null };

  it("無位置事件不畫標記並說明筆數；有位置者可用鍵盤開啟", async () => {
    startServer({ eventItems: [positioned, unpositioned] });
    renderPage();

    const marker = await screen.findByRole("button", { name: /感測站異常事件.*station-7.*evt-1/ });
    expect(document.querySelectorAll(".leaflet-marker-icon")).toHaveLength(1);
    const notice = screen.getByText(/1 筆事件沒有位置，未顯示在地圖上/);
    expect(within(notice).getByRole("link", { name: "事件清單" }).getAttribute("href")).toBe(
      "#/events",
    );
    fireEvent.keyDown(marker, { key: "Enter", keyCode: 13 });
    const panel = await screen.findByRole("region", { name: "事件明細" });
    expect(await within(panel).findByText("evt-1")).toBeDefined();
    expect(within(panel).getByText("最高緩衝筆數").nextElementSibling?.textContent).toBe("48 筆");
  });

  it("只有無位置事件時地圖停在初始視角", async () => {
    const create = vi.spyOn(L, "map");
    const fit = vi.spyOn(L.Map.prototype, "fitBounds");
    startServer({ eventItems: [unpositioned] });
    renderPage();

    expect(await screen.findByText(/1 筆事件沒有位置/)).toBeDefined();
    const map = create.mock.results[0].value as L.Map;
    expect(document.querySelectorAll(".leaflet-marker-icon")).toHaveLength(0);
    expect(fit).not.toHaveBeenCalled();
    expect(map.getCenter()).toEqual(L.latLng(INITIAL_VIEW.center));
    expect(screen.queryByText(/目前沒有可顯示的資料/)).toBeNull();
  });

  it("事件都有位置時不顯示缺位置說明", async () => {
    startServer({ eventItems: [positioned] });
    renderPage();
    await screen.findByRole("button", { name: /evt-1/ });
    expect(screen.queryByText(/沒有位置/)).toBeNull();
  });

  it("啟動事件標記、開啟明細、處置後重新載入事件", async () => {
    const server = startServer();
    renderPage();

    const marker = await screen.findByRole("button", { name: /無 AIS 目標事件，待確認.*evt-1/ });
    expect(document.querySelectorAll(".map-uncertainty")).toHaveLength(1);
    expect(server.urls).toContain(`/api/detections?limit=${DETECTION_LIMIT}`);
    fireEvent.keyDown(marker, { key: "Enter", keyCode: 13 });

    const panel = await screen.findByRole("region", { name: "事件明細" });
    await within(panel).findByText("人工處置");
    const wrapper = screen.getByRole("group", { name: "事件處置面板" });
    expect(document.activeElement).toBe(wrapper);
    expect(marker.getAttribute("aria-current")).toBe("true");
    const before = eventListRequests(server.urls).length;
    fireEvent.click(within(panel).getByRole("radio", { name: "已確認" }));
    fireEvent.click(within(panel).getByRole("button", { name: "送出處置" }));

    expect(await within(panel).findByText(/已記錄處置：已確認/)).toBeDefined();
    await waitFor(() => expect(eventListRequests(server.urls).length).toBe(before + 1));
    expect(await screen.findByRole("button", { name: /事件，已確認.*evt-1/ })).toBeDefined();
    expect(server.posted).toHaveLength(1);
    expect(screen.getByRole("region", { name: "事件明細" })).toBeDefined();

    // 事件重新載入後，焦點須回到畫面上的那一個標記
    fireEvent.click(within(panel).getByRole("button", { name: "關閉明細" }));
    expect(screen.queryByRole("region", { name: "事件明細" })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /事件，已確認.*evt-1/ }));
  });

  it("處置衝突後地圖上的事件重新載入為最新狀態", async () => {
    const server = startServer({ conflict: true });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /事件，待確認.*evt-1/ }));
    const panel = await screen.findByRole("region", { name: "事件明細" });
    fireEvent.click(await within(panel).findByRole("radio", { name: "已確認" }));
    const before = eventListRequests(server.urls).length;
    fireEvent.click(within(panel).getByRole("button", { name: "送出處置" }));

    expect(await screen.findByRole("button", { name: /事件，持續觀察.*evt-1/ })).toBeDefined();
    expect(within(panel).getByText(/本次處置未寫入/)).toBeDefined();
    expect(eventListRequests(server.urls)).toHaveLength(before + 1);
  });

  async function disposeFirstEvent() {
    fireEvent.click(await screen.findByRole("button", { name: /evt-1/ }));
    const panel = await screen.findByRole("region", { name: "事件明細" });
    fireEvent.click(await within(panel).findByRole("radio", { name: "已確認" }));
    fireEvent.click(within(panel).getByRole("button", { name: "送出處置" }));
    await within(panel).findByText(/已記錄處置：已確認/);
    return panel;
  }

  it("關閉明細後事件才重新載入，焦點仍在同一事件的標記上", async () => {
    const server = startServer({ reloadedEvents: (current) => [current] });
    renderPage();
    const panel = await disposeFirstEvent();
    fireEvent.click(within(panel).getByRole("button", { name: "關閉明細" }));
    await server.releaseEvents();
    const marker = await screen.findByRole("button", { name: /事件，已確認.*evt-1/ });
    expect(document.activeElement).toBe(marker);
  });

  it("焦點所在的事件重新載入後消失，焦點改到地圖", async () => {
    const server = startServer({ reloadedEvents: () => [] });
    renderPage();
    const panel = await disposeFirstEvent();
    fireEvent.click(within(panel).getByRole("button", { name: "關閉明細" }));
    await server.releaseEvents();
    await waitFor(() => expect(screen.queryByRole("button", { name: /evt-1/ })).toBeNull());
    expect(document.activeElement).toBe(screen.getByRole("region", { name: "海域態勢圖" }));
  });

  it("焦點在他處時重新載入不搶焦點，也不移動地圖", async () => {
    const create = vi.spyOn(L, "map");
    // 新位置遠在畫面外，標記若被聚焦就會平移地圖
    const server = startServer({ reloadedEvents: (current) => [{ ...current, lat: 30 }] });
    renderPage();
    await disposeFirstEvent();
    const map = create.mock.results[0].value as L.Map;
    const center = map.getCenter();
    const layer = screen.getByRole("checkbox", { name: "軌跡" });
    layer.focus();
    await server.releaseEvents();
    await screen.findByRole("button", { name: /事件，已確認.*evt-1/ });
    expect(document.activeElement).toBe(layer);
    expect(map.getCenter()).toEqual(center);
  });

  it("清除軌跡後焦點移到該船舶標記", async () => {
    startServer();
    renderPage();
    const marker = await screen.findByRole("button", { name: /船舶 416000001/ });
    fireEvent.click(marker);
    fireEvent.click(screen.getByRole("button", { name: "清除軌跡" }));
    expect(document.activeElement).toBe(marker);
  });

  it("船舶圖層關閉時清除軌跡，焦點移到地圖", async () => {
    startServer();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /船舶 416000001/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: "船舶" }));
    fireEvent.click(screen.getByRole("button", { name: "清除軌跡" }));
    expect(document.activeElement).toBe(screen.getByRole("region", { name: "海域態勢圖" }));
  });

  it("事件圖層關閉時關閉明細，焦點回到地圖", async () => {
    startServer();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /evt-1/ }));
    const panel = await screen.findByRole("region", { name: "事件明細" });
    fireEvent.click(screen.getByRole("checkbox", { name: "事件" }));
    fireEvent.click(within(panel).getByRole("button", { name: "關閉明細" }));
    expect(document.activeElement).toBe(screen.getByRole("region", { name: "海域態勢圖" }));
  });

  it("選取船舶載入軌跡；圖層開關與超量提示", async () => {
    const server = startServer();
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: /船舶 416000001/ }));
    await waitFor(() => expect(document.querySelectorAll(".map-track-point")).toHaveLength(1));
    expect(server.urls).toContain("/api/vessels/416000001/track");
    expect(screen.getByText("RF 偵測：顯示最近 0／共 1200 筆")).toBeDefined();

    const events = screen.getByRole("checkbox", { name: "事件" });
    fireEvent.click(events);
    expect(document.querySelectorAll(".map-uncertainty, .map-marker .map-shape-diamond")).toHaveLength(0);
    fireEvent.click(events);
    expect(document.querySelectorAll(".map-marker .map-shape-diamond")).toHaveLength(1);
  });

  it("船舶與軌跡超量時顯示實際總數", async () => {
    startServer({ vesselTotal: 7, trackTotal: 9 });
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: /船舶 416000001/ }));

    expect(screen.getByText("船舶：依 MMSI 排序僅顯示前 1／共 7 艘")).toBeDefined();
    expect(await screen.findByText("軌跡：顯示最近 1／共 9 筆")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "清除軌跡" }));
    expect(screen.queryByText(/軌跡：顯示最近/)).toBeNull();
  });

  it("船舶與軌跡完整時不顯示筆數說明", async () => {
    startServer();
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: /船舶 416000001/ }));
    await waitFor(() => expect(document.querySelectorAll(".map-track-point")).toHaveLength(1));

    expect(screen.queryByText(/^(船舶|軌跡)：/)).toBeNull();
  });

  it("重試按鈕不停用；按下後隨即消失，焦點留在地圖欄", async () => {
    const server = startServer({ failVessels: true });
    renderPage();
    const retry = await screen.findByRole<HTMLButtonElement>("button", { name: "重試船舶" });
    const requests = () => server.urls.filter((url) => url === "/api/vessels").length;
    const before = requests();
    expect(retry.disabled).toBe(false);
    retry.focus();

    fireEvent.click(retry);

    const column = screen.getByRole("group", { name: "地圖與資料狀態" });
    expect(document.activeElement).toBe(column);
    await screen.findByRole("button", { name: "重試船舶" });
    expect(document.activeElement).toBe(column);
    expect(requests()).toBe(before + 1);
  });

  it("事件重新載入失敗時註明地圖上是舊資料", async () => {
    startServer();
    const base = globalThis.fetch;
    let broken = false;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) =>
      broken && url.startsWith("/api/events?")
        ? json({ error: { code: "x", message: "服務暫停" } }, 500)
        : base(url, init),
    );
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /evt-1/ }));
    const panel = await screen.findByRole("region", { name: "事件明細" });
    fireEvent.click(await within(panel).findByRole("radio", { name: "已確認" }));
    expect(screen.queryByText("以下為上次成功載入的資料。")).toBeNull();

    broken = true;
    fireEvent.click(within(panel).getByRole("button", { name: "送出處置" }));

    expect((await screen.findByRole("alert")).textContent).toContain(
      "無法載入事件：服務暫停 以下為上次成功載入的資料。",
    );
    expect(screen.getByRole("button", { name: /事件，待確認.*evt-1/ })).toBeDefined();
  });

  it("地圖下方提供 RF 偵測表格", async () => {
    startServer();
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) =>
      url.startsWith("/api/detections")
        ? json({ items: [detection], total: 1 })
        : base(url, init),
    );
    renderPage();

    const toggle = await screen.findByText("以表格檢視 RF 偵測");
    const map = screen.getByRole("region", { name: "海域態勢圖" });
    expect(map.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(toggle);
    expect(await screen.findByRole("rowheader", { name: "det-1" })).toBeDefined();
  });

  it("單一來源失敗時仍顯示地圖與其他資料", async () => {
    startServer({ failVessels: true });
    renderPage();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("無法載入船舶：服務暫停");
    expect(alert.textContent).not.toContain("上次成功載入");
    expect(await screen.findByRole("button", { name: /evt-1/ })).toBeDefined();
    expect(screen.getByRole("region", { name: "海域態勢圖" })).toBeDefined();
  });

  const timeLine = () => screen.queryByText(/^地圖資料載入時間/)?.textContent;

  it("重新載入會重抓四個來源；載入中焦點留在按鈕，地圖中心不變", async () => {
    const create = vi.spyOn(L, "map");
    const server = startServer();
    const base = globalThis.fetch;
    let moved = false;
    // 新位置遠在畫面外，重新調整視角的話中心一定改變
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      const response = await base(url, init);
      return moved && url === "/api/vessels"
        ? json({ items: [{ ...vessel, lat: 30 }], total: 1 })
        : response;
    });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /船舶 416000001/ }));
    await waitFor(() => expect(document.querySelectorAll(".map-track-point")).toHaveLength(1));
    const map = create.mock.results[0].value as L.Map;
    const center = map.getCenter();
    const button = screen.getByRole<HTMLButtonElement>("button", { name: "重新載入" });
    button.focus();
    server.urls.length = 0;
    moved = true;

    // 載入訊息的 live region 須常駐，只替換內容，螢幕閱讀器才會朗讀
    const heading = screen.getByRole("heading", { name: "態勢地圖" });
    const status = heading.parentElement?.querySelector('[role="status"]');
    expect(status?.textContent).toBe("");

    fireEvent.click(button);

    expect(screen.getByText("地圖資料載入中…")).toBe(status);
    expect(button.disabled).toBe(false);
    expect(document.activeElement).toBe(button);
    await waitFor(() => expect(screen.queryByText("地圖資料載入中…")).toBeNull());
    expect(status?.isConnected).toBe(true);
    expect([...server.urls].sort()).toEqual(
      [
        `/api/detections?limit=${DETECTION_LIMIT}`,
        expect.stringMatching(/^\/api\/events\?/),
        "/api/vessels",
        "/api/vessels/416000001/track",
      ],
    );
    expect(document.activeElement).toBe(button);
    expect(map.getCenter()).toEqual(center);
  });

  it("未選取船舶時重新載入不請求軌跡", async () => {
    const server = startServer();
    renderPage();
    await screen.findByRole("button", { name: /船舶 416000001/ });
    server.urls.length = 0;

    fireEvent.click(screen.getByRole("button", { name: "重新載入" }));

    await waitFor(() => expect(screen.queryByText("地圖資料載入中…")).toBeNull());
    expect(server.urls).toHaveLength(3);
  });

  it("載入時間在重新載入成功後前進；任一來源失敗則停在舊值", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-02-01T00:00:00Z"));
    startServer();
    const base = globalThis.fetch;
    let broken = false;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) =>
      broken && url.startsWith("/api/detections")
        ? json({ error: { code: "x", message: "服務暫停" } }, 500)
        : base(url, init),
    );
    renderPage();
    expect(timeLine()).toBeUndefined();
    await waitFor(() => expect(timeLine()).toContain("地圖資料載入時間 2026-02-01 00:00:00 UTC"));
    const reload = () => fireEvent.click(screen.getByRole("button", { name: "重新載入" }));
    const settled = () =>
      waitFor(() => expect(screen.queryByText("地圖資料載入中…")).toBeNull());

    vi.setSystemTime(new Date("2026-02-01T00:05:00Z"));
    reload();
    await settled();
    expect(timeLine()).toContain("地圖資料載入時間 2026-02-01 00:05:00 UTC");

    broken = true;
    vi.setSystemTime(new Date("2026-02-01T00:10:00Z"));
    reload();
    await settled();
    expect(timeLine()).toContain("地圖資料載入時間 2026-02-01 00:05:00 UTC");
    expect(screen.getByRole("alert").textContent).toContain("無法載入RF 偵測：服務暫停");
  });

  it("軌跡重新載入失敗時載入時間停在舊值", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-02-01T00:00:00Z"));
    startServer();
    const base = globalThis.fetch;
    let broken = false;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) =>
      broken && url.startsWith("/api/vessels/")
        ? json({ error: { code: "x", message: "服務暫停" } }, 500)
        : base(url, init),
    );
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /船舶 416000001/ }));
    await waitFor(() => expect(document.querySelectorAll(".map-track-point")).toHaveLength(1));

    broken = true;
    vi.setSystemTime(new Date("2026-02-01T00:10:00Z"));
    fireEvent.click(screen.getByRole("button", { name: "重新載入" }));

    expect((await screen.findByRole("alert")).textContent).toContain(
      "無法載入軌跡：服務暫停 以下為上次成功載入的資料。",
    );
    await waitFor(() => expect(screen.queryByText("地圖資料載入中…")).toBeNull());
    expect(timeLine()).toContain("地圖資料載入時間 2026-02-01 00:00:00 UTC");

    // 清除軌跡後畫面上只剩三個來源的資料
    fireEvent.click(screen.getByRole("button", { name: "清除軌跡" }));
    expect(timeLine()).toContain("地圖資料載入時間 2026-02-01 00:10:00 UTC");
  });

  it("已載入合成資料最新時間取自已載入的項目", async () => {
    startServer();
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) =>
      url.startsWith("/api/detections")
        ? json({ items: [{ ...detection, event_time: "2026-01-01T00:00:30Z" }], total: 1 })
        : base(url, init),
    );
    renderPage();
    // 事件的 ended_at 晚於偵測與船舶；處理時間 detected_at 不算
    await waitFor(() =>
      expect(timeLine()).toContain("；已載入合成資料最新時間 2026-01-01 00:01:00 UTC"),
    );
  });

  it("清單都是空的時省略已載入合成資料最新時間", async () => {
    startServer({ eventItems: [] });
    renderPage();
    await waitFor(() => expect(timeLine()).toBeDefined());
    await waitFor(() => expect(screen.queryByText("地圖資料載入中…")).toBeNull());
    expect(timeLine()).not.toContain("已載入合成資料最新時間");
  });

  const LATER = "2026-01-01T00:05:00Z";
  const latestLine = "；已載入合成資料最新時間 2026-01-01 00:05:00 UTC";

  it.each([
    ["船舶的 last_event_time", "/api/vessels", { ...vessel, last_event_time: LATER }],
    ["偵測的 event_time", "/api/detections", { ...detection, event_time: LATER }],
  ])("最新時間可來自%s", async (_name, path, item) => {
    startServer();
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) =>
      url.split("?")[0] === path ? json({ items: [item], total: 1 }) : base(url, init),
    );
    renderPage();
    await waitFor(() => expect(timeLine()).toContain(latestLine));
  });

  it("最新時間可來自已選船舶的軌跡點", async () => {
    startServer();
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) =>
      url.startsWith("/api/vessels/")
        ? json({ mmsi: vessel.mmsi, points: [{ ...trackPoint, event_time: LATER }], total: 1 })
        : base(url, init),
    );
    renderPage();
    const marker = await screen.findByRole("button", { name: /船舶 416000001/ });
    await waitFor(() => expect(timeLine()).toContain("00:01:00 UTC"));

    fireEvent.click(marker);

    await waitFor(() => expect(timeLine()).toContain(latestLine));
  });

  it("首次載入有一個來源失敗時仍顯示時間列", async () => {
    startServer({ failVessels: true });
    renderPage();
    await screen.findByRole("alert");
    await waitFor(() => expect(screen.queryByText("地圖資料載入中…")).toBeNull());
    expect(timeLine()).toContain("地圖資料載入時間");
  });

  it("首次載入全部失敗時不顯示時間列", async () => {
    startServer();
    vi.stubGlobal("fetch", async () => json({ error: { code: "x", message: "服務暫停" } }, 500));
    renderPage();
    await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(3));
    expect(timeLine()).toBeUndefined();
  });
});
