import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type {
  DashboardSummary,
  EventCounts,
  EventSummary,
  ItemList,
  TrendBucket,
} from "../api/types";
import { App } from "../App";
import { layoutTrend } from "../components/overview/trend";
import { DispositionProvider, useDispositions } from "../dispositions";
import { OverviewPage } from "./OverviewPage";

function bucket(hour: number, counts: Partial<EventCounts> = {}): TrendBucket {
  return {
    bucket_start: `2026-01-01T0${hour}:00:00Z`,
    counts: { dark_target: 0, ais_gap: 0, implausible_jump: 0, station_degraded: 0, ...counts },
  };
}

const summary: DashboardSummary = {
  synthetic: true,
  data_time: "2026-01-01T02:30:00Z",
  vessels_total: 41,
  events_pending: 7,
  stations: { total: 5, healthy: 3 },
  quality: { score: 0.98765, valid: 800, quarantined: 10 },
  event_trend: [bucket(0, { dark_target: 2, ais_gap: 1 }), bucket(1), bucket(2, { ais_gap: 4 })],
};

const emptySummary: DashboardSummary = {
  synthetic: true,
  data_time: null,
  vessels_total: 0,
  events_pending: 0,
  stations: { total: 0, healthy: 0 },
  quality: { score: null, valid: 0, quarantined: 0 },
  event_trend: [],
};

function event(id: string, mmsi: string | null): EventSummary {
  return {
    event_id: id,
    batch_id: "batch-1",
    event_type: "dark_target",
    status: "pending",
    mmsi,
    station_id: null,
    started_at: "2026-01-01T00:00:00Z",
    ended_at: "2026-01-01T00:01:00Z",
    lat: 10,
    lon: 20,
    position_uncertainty_m: null,
    confidence: null,
    detected_at: "2026-01-01T00:02:00Z",
    is_current: true,
  };
}

const pending: ItemList<EventSummary> = {
  items: [event("evt-a1", null), event("evt-b2", "999000001")],
  total: 2,
};

/** 回應為 null 代表該端點失敗 */
function stubApi(
  summaryBody: DashboardSummary | null,
  eventsBody: ItemList<EventSummary> | null = pending,
) {
  const fetchMock = vi.fn(async (input: string) => {
    const body = input.startsWith("/api/dashboard/summary") ? summaryBody : eventsBody;
    return body === null
      ? Response.json({ error: { code: "boom", message: "服務異常" } }, { status: 500 })
      : Response.json(body);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const loadingNotice = () => screen.queryByText("總覽資料載入中…");

function card(label: string): HTMLElement {
  return screen.getByRole("link", { name: new RegExp(`^${label}`) });
}

describe("OverviewPage", () => {
  it.each([
    [summary, ["41", "7", "3／5", "98.77%"], "有效 800 筆，隔離 10 筆"],
    [
      {
        ...summary,
        vessels_total: 12,
        events_pending: 90,
        stations: { total: 8, healthy: 8 },
        quality: { score: 0.5, valid: 3, quarantined: 3 },
      },
      ["12", "90", "8／8", "50.00%"],
      "有效 3 筆，隔離 3 筆",
    ],
  ])("指標卡顯示 API 回應的值並連到明細頁", async (body, values, note) => {
    stubApi(body);
    render(<OverviewPage />, { wrapper: DispositionProvider });
    await screen.findByText(/指標依合成資料時間 2026-01-01 02:30:00 UTC/);
    const cards = [
      ["監測船舶數", "#/map"],
      ["待確認事件", "#/events?status=pending"],
      ["感測站健康", "#/system"],
      ["資料品質分數", "#/pipeline"],
    ] as const;
    cards.forEach(([label, href], index) => {
      expect(card(label).getAttribute("href")).toBe(href);
      expect(card(label).querySelector("strong")?.textContent).toBe(values[index]);
    });
    expect(card("資料品質分數").textContent).toContain(note);
  });

  it("待確認事件卡開啟已篩選的事件清單", async () => {
    const fetchMock = stubApi(summary);
    render(<App />);
    await screen.findByText(/指標依合成資料時間/);

    fireEvent.click(card("待確認事件"));

    await screen.findByRole("heading", { name: "事件清單" });
    expect(screen.getByRole<HTMLSelectElement>("combobox", { name: "事件狀態" }).value).toBe(
      "pending",
    );
    await screen.findByText("共 2 筆");
    expect(fetchMock.mock.calls.map(([url]) => url)).toContain(
      "/api/events?status=pending&limit=200&offset=0",
    );
  });

  it("空資料庫顯示說明且不畫圖", async () => {
    stubApi(emptySummary, { items: [], total: 0 });
    render(<OverviewPage />, { wrapper: DispositionProvider });
    await screen.findByText("docker compose logs demo-data");
    expect(screen.getByText("docker compose up")).toBeTruthy();
    expect(card("資料品質分數").textContent).toContain("尚無資料");
    expect(card("資料品質分數").textContent).not.toContain("%");
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.getByText("目前沒有待確認事件。")).toBeTruthy();
  });

  it("訊息全數遭隔離時指向資料管線頁面", async () => {
    stubApi(
      { ...emptySummary, quality: { score: 0, valid: 0, quarantined: 12 } },
      { items: [], total: 0 },
    );
    render(<OverviewPage />, { wrapper: DispositionProvider });
    const link = await screen.findByRole("link", { name: "資料管線頁面" });
    expect(link.getAttribute("href")).toBe("#/pipeline");
    expect(screen.getByText(/目前還沒有有效資料/)).toBeTruthy();
    expect(screen.queryByText("docker compose up")).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
  });

  it("有資料但趨勢時段全為零時顯示說明且不畫圖", async () => {
    stubApi({ ...summary, event_trend: [bucket(0), bucket(1)] });
    render(<OverviewPage />, { wrapper: DispositionProvider });
    expect(await screen.findByText("趨勢時段內沒有事件。")).toBeTruthy();
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.queryByText("docker compose up")).toBeNull();
  });

  it("重新載入失敗時保留舊資料並註明", async () => {
    stubApi(summary);
    render(<OverviewPage />, { wrapper: DispositionProvider });
    const button = screen.getByRole<HTMLButtonElement>("button", { name: "重新載入" });
    await waitFor(() => {
      expect(button.disabled).toBe(false);
      expect(loadingNotice()).toBeNull();
    });
    expect(screen.queryByText(/上次成功載入/)).toBeNull();
    stubApi(null, null);
    fireEvent.click(button);
    await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(2));
    for (const alert of screen.getAllByRole("alert")) {
      expect(alert.textContent).toContain("以下為上次成功載入的資料");
    }
    expect(card("監測船舶數").textContent).toContain("41");
    expect(screen.getByRole("table", { name: "待處理事件" })).toBeTruthy();
  });

  it("趨勢表格對應各時間桶，不列出沒有事件的類型", async () => {
    stubApi(summary);
    render(<OverviewPage />, { wrapper: DispositionProvider });
    const chart = await screen.findByRole("img");
    expect(chart.getAttribute("aria-label")).toContain("無 AIS 目標 2 件、AIS 中斷 5 件");
    expect(chart.querySelectorAll("rect")).toHaveLength(3);
    const table = screen.getByRole("table", { name: "各小時事件數", hidden: true });
    const rows = within(table)
      .getAllByRole("row", { hidden: true })
      .map((row) => Array.from(row.children, (cell) => cell.textContent));
    expect(rows).toEqual([
      ["時段開始", "無 AIS 目標", "AIS 中斷"],
      ["2026-01-01 00:00:00 UTC", "2", "1"],
      ["2026-01-01 01:00:00 UTC", "0", "0"],
      ["2026-01-01 02:00:00 UTC", "0", "4"],
    ]);
    expect(screen.queryByText("位置跳變")).toBeNull();
    expect(screen.queryByText("感測站異常")).toBeNull();
  });

  it("待處理事件各自連到明細，未截斷時不顯示筆數提示", async () => {
    stubApi(summary);
    render(<OverviewPage />, { wrapper: DispositionProvider });
    const first = await screen.findByRole("link", { name: "檢視 無 AIS 目標 事件 evt-a1" });
    expect(first.getAttribute("href")).toBe("#/events/evt-a1");
    expect(
      screen.getByRole("link", { name: "檢視 無 AIS 目標 事件 evt-b2" }).getAttribute("href"),
    ).toBe("#/events/evt-b2");
    const table = screen.getByRole("table", { name: "待處理事件" });
    expect(within(table).getByText("無")).toBeTruthy();
    expect(within(table).getByText("999000001")).toBeTruthy();
    expect(screen.queryByText(/顯示 \d+ 筆/)).toBeNull();
  });

  it("待處理事件以 MMSI／感測站欄識別感測站事件與船舶事件", async () => {
    const station: EventSummary = {
      ...event("evt-s1", null),
      event_type: "station_degraded",
      station_id: "station-7",
      lat: null,
      lon: null,
    };
    stubApi(summary, {
      items: [station, event("evt-b2", "999000001"), event("evt-a1", null)],
      total: 3,
    });
    render(<OverviewPage />, { wrapper: DispositionProvider });
    const table = await screen.findByRole("table", { name: "待處理事件" });
    expect(within(table).getByRole("columnheader", { name: "MMSI／感測站" })).toBeTruthy();
    const identity = (id: string) =>
      within(table).getByRole("link", { name: new RegExp(id) }).closest("tr")?.children[2]
        .textContent;
    expect(identity("evt-s1")).toBe("station-7");
    expect(identity("evt-b2")).toBe("999000001");
    expect(identity("evt-a1")).toBe("無");
  });

  it("截斷時顯示兩個筆數", async () => {
    const fetchMock = stubApi(summary, { ...pending, total: 34 });
    render(<OverviewPage />, { wrapper: DispositionProvider });
    expect(await screen.findByText("顯示 2 筆，共 34 筆")).toBeTruthy();
    expect(fetchMock.mock.calls.map(([url]) => url)).toContain(
      "/api/events?status=pending&limit=10",
    );
  });

  it("指標失敗時仍顯示事件清單", async () => {
    stubApi(null);
    render(<OverviewPage />, { wrapper: DispositionProvider });
    expect((await screen.findByRole("alert")).textContent).toBe("無法載入總覽指標：服務異常");
    expect(await screen.findByRole("table", { name: "待處理事件" })).toBeTruthy();
  });

  it("事件清單失敗時仍顯示指標", async () => {
    stubApi(summary, null);
    render(<OverviewPage />, { wrapper: DispositionProvider });
    expect((await screen.findByRole("alert")).textContent).toBe("無法載入待處理事件：服務異常");
    expect(await screen.findByRole("img")).toBeTruthy();
    expect(card("監測船舶數").textContent).toContain("41");
  });

  it("重新載入按鈕在載入中不停用，焦點不遺失", async () => {
    stubApi(summary);
    render(<OverviewPage />, { wrapper: DispositionProvider });
    const button = screen.getByRole<HTMLButtonElement>("button", { name: "重新載入" });
    await waitFor(() => expect(loadingNotice()).toBeNull());
    button.focus();

    fireEvent.click(button);

    expect(loadingNotice()).not.toBeNull();
    expect(button.disabled).toBe(false);
    expect(document.activeElement).toBe(button);
    await waitFor(() => expect(loadingNotice()).toBeNull());
    expect(document.activeElement).toBe(button);
  });

  it("重新載入會同時重抓兩個端點", async () => {
    const fetchMock = stubApi(summary);
    render(<OverviewPage />, { wrapper: DispositionProvider });
    const button = screen.getByRole<HTMLButtonElement>("button", { name: "重新載入" });
    await waitFor(() => {
      expect(button.disabled).toBe(false);
      expect(loadingNotice()).toBeNull();
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    fireEvent.click(button);
    await waitFor(() => {
      expect(button.disabled).toBe(false);
      expect(loadingNotice()).toBeNull();
    });
    expect(fetchMock.mock.calls.slice(2).map(([url]) => url)).toEqual([
      "/api/dashboard/summary",
      "/api/events?status=pending&limit=10",
    ]);
  });
});

function DisposeButton() {
  const { submit } = useDispositions();
  return (
    <button
      type="button"
      onClick={() =>
        submit("evt-a1", {
          status: "confirmed",
          expected_status: "pending",
          operator_role: "duty_operator",
          note: "",
        })
      }
    >
      處置 evt-a1
    </button>
  );
}

describe("處置結果到達時的總覽", () => {
  it("重新載入待處理事件與待確認數", async () => {
    let disposed = false;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      if (init.method === "POST") {
        disposed = true;
        return Response.json({}, { status: 201 });
      }
      if (url.startsWith("/api/dashboard/summary")) {
        return Response.json({ ...summary, events_pending: disposed ? 6 : 7 });
      }
      return Response.json(disposed ? { items: [pending.items[1]], total: 1 } : pending);
    });
    render(
      <DispositionProvider>
        <DisposeButton />
        <OverviewPage />
      </DispositionProvider>,
    );
    await screen.findByRole("link", { name: /evt-a1/ });
    expect(card("待確認事件").querySelector("strong")?.textContent).toBe("7");

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "處置 evt-a1" }));
    });

    await waitFor(() => expect(screen.queryByRole("link", { name: /evt-a1/ })).toBeNull());
    expect(screen.getByRole("link", { name: /evt-b2/ })).toBeDefined();
    await waitFor(() =>
      expect(card("待確認事件").querySelector("strong")?.textContent).toBe("6"),
    );
  });
});

describe("layoutTrend", () => {
  it("區段高度與件數成比例並由下往上堆疊", () => {
    const { axisMax, bars } = layoutTrend(summary.event_trend, 100);
    expect(axisMax).toBe(4);
    expect(bars[0]).toEqual([
      { type: "dark_target", count: 2, y: 50, height: 50 },
      { type: "ais_gap", count: 1, y: 25, height: 25 },
    ]);
    expect(bars[1]).toEqual([]);
    expect(bars[2]).toEqual([{ type: "ais_gap", count: 4, y: 0, height: 100 }]);
  });

  it("全零時段不除以零", () => {
    const layout = layoutTrend([bucket(0), bucket(1)], 100);
    expect(layout).toMatchObject({ types: [], axisMax: 1, ticks: [0, 1], bars: [[], []] });
  });
});
