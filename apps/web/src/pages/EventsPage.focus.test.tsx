import { act, fireEvent, render, screen } from "@testing-library/react";
import { StrictMode, type ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import type { EventDetail, EventSummary } from "../api/types";
import { DispositionProvider } from "../dispositions";
import { RoleProvider } from "../role";
import { EventsPage } from "./EventsPage";

function summary(eventId: string): EventSummary {
  return {
    event_id: eventId,
    batch_id: "batch-1",
    event_type: "ais_gap",
    status: "pending",
    mmsi: "000000001",
    station_id: null,
    started_at: "2026-01-01T00:00:00Z",
    ended_at: "2026-01-01T00:01:00Z",
    lat: 10,
    lon: 20,
    position_uncertainty_m: 300,
    confidence: null,
    detected_at: "2026-01-01T00:02:00Z",
    is_current: true,
  };
}

function detail(eventId: string): EventDetail {
  return {
    ...summary(eventId),
    details: {
      kind: "ais_gap",
      duration_s: 900,
      threshold_s: 600,
      evidence: [],
      evidence_total: 0,
    },
    track_fragment: [],
    correlations: [],
    correlations_total: 0,
    dispositions: [],
    data_version: 1,
  };
}

function startServer() {
  const server = {
    items: [summary("evt-1"), summary("evt-2")],
    /** 設定後清單請求要等它完成才回應 */
    gate: null as Promise<void> | null,
  };
  vi.stubGlobal("fetch", async (url: string) => {
    if (!url.startsWith("/api/events/")) {
      await server.gate;
    }
    const body = url.startsWith("/api/events/")
      ? detail(url.slice("/api/events/".length))
      : { items: server.items, total: server.items.length };
    return new Response(JSON.stringify(body));
  });
  return server;
}

function Providers({ children }: { children: ReactNode }) {
  return (
    <StrictMode>
      <RoleProvider>
        <DispositionProvider>{children}</DispositionProvider>
      </RoleProvider>
    </StrictMode>
  );
}

const rowButton = (eventId: string) =>
  screen.findByRole("button", { name: new RegExp(`檢視 .*${eventId}`) });
const panel = () => screen.getByRole("region", { name: "事件明細" });
const closeButton = () => screen.getByRole("button", { name: "關閉明細" });
/** 模擬使用者把焦點移到別處 */
const leave = () => screen.getByRole("combobox", { name: "事件類型" }).focus();

describe("事件清單的焦點管理", () => {
  it("檢視時焦點移到明細，重選同一列或換一列亦同", async () => {
    startServer();
    render(<EventsPage />, { wrapper: Providers });
    const first = await rowButton("evt-1");

    fireEvent.click(first);
    expect(document.activeElement).toBe(panel());

    leave();
    fireEvent.click(first);
    expect(document.activeElement).toBe(panel());

    leave();
    fireEvent.click(await rowButton("evt-2"));
    expect(document.activeElement).toBe(panel());
  });

  it("關閉明細後焦點回到該列的按鈕", async () => {
    startServer();
    render(<EventsPage />, { wrapper: Providers });
    const second = await rowButton("evt-2");
    fireEvent.click(second);

    closeButton().focus();
    fireEvent.click(closeButton());

    expect(screen.queryByRole("region", { name: "事件明細" })).toBeNull();
    expect(document.activeElement).toBe(second);
  });

  it("該列已不在清單時，關閉後焦點移到清單", async () => {
    const server = startServer();
    render(<EventsPage />, { wrapper: Providers });
    fireEvent.click(await rowButton("evt-2"));
    server.items = [summary("evt-1")];
    fireEvent.click(screen.getByRole("button", { name: "重新載入" }));
    await screen.findByText("共 1 筆");

    closeButton().focus();
    fireEvent.click(closeButton());

    expect(document.activeElement).toBe(screen.getByRole("region", { name: "事件列表" }));
  });

  it("由網址開啟的事件不搶走焦點，先前檢視過也一樣", async () => {
    startServer();
    const view = render(<EventsPage initialEventId="evt-1" />, { wrapper: Providers });
    await screen.findByText("判定依據");
    await rowButton("evt-1");
    expect(document.activeElement).toBe(document.body);

    fireEvent.click(await rowButton("evt-1"));
    leave();
    const elsewhere = document.activeElement;
    view.rerender(<EventsPage initialEventId="evt-2" />);
    await screen.findByText("evt-2", { selector: "dd" });

    expect(document.activeElement).toBe(elsewhere);
  });

  const list = () => screen.getByRole("region", { name: "事件列表" });
  const reloadButton = () => screen.getByRole<HTMLButtonElement>("button", { name: "重新載入" });

  /** 按下重新載入並扣住回應，期間把焦點移到指定列 */
  async function reloadThenFocusRow(server: ReturnType<typeof startServer>, eventId: string) {
    let respond: () => void = () => undefined;
    server.gate = new Promise<void>((resolve) => (respond = resolve));
    reloadButton().focus();
    fireEvent.click(reloadButton());
    // 載入中停用按鈕會讓鍵盤焦點遺失
    expect(reloadButton().disabled).toBe(false);
    const row = await rowButton(eventId);
    row.focus();
    return { row, respond: () => act(async () => respond()) };
  }

  it("焦點所在的列在重新載入後消失時，焦點移到清單", async () => {
    const server = startServer();
    render(<EventsPage />, { wrapper: Providers });
    await rowButton("evt-2");
    const { row, respond } = await reloadThenFocusRow(server, "evt-2");
    server.items = [summary("evt-1")];
    expect(document.activeElement).toBe(row);

    await respond();

    expect(row.isConnected).toBe(false);
    expect(document.activeElement).toBe(list());
  });

  it("焦點所在的列仍在時，重新載入不移動焦點", async () => {
    const server = startServer();
    render(<EventsPage />, { wrapper: Providers });
    await rowButton("evt-2");
    const { row, respond } = await reloadThenFocusRow(server, "evt-2");
    server.items = [summary("evt-2")];

    await respond();

    await screen.findByText("共 1 筆");
    expect(document.activeElement).toBe(row);
  });

  /** 開啟 #/events/evt-1 後回到 #/events，等同瀏覽器上一頁 */
  async function openByRoute() {
    const view = render(<EventsPage initialEventId="evt-1" />, { wrapper: Providers });
    await screen.findByText("判定依據");
    await rowButton("evt-1");
    return () => view.rerender(<EventsPage />);
  }

  it.each([
    ["明細本身", () => panel()],
    ["明細內的控制項", () => screen.getByRole("radio", { name: "已確認" })],
  ])("焦點在%s時按上一頁，焦點回到該列", async (_name, target) => {
    startServer();
    const back = await openByRoute();
    target().focus();
    expect(panel().contains(document.activeElement)).toBe(true);

    back();

    expect(screen.queryByRole("region", { name: "事件明細" })).toBeNull();
    expect(document.activeElement).toBe(await rowButton("evt-1"));
  });

  it("按上一頁時該列已不在清單，焦點移到清單", async () => {
    const server = startServer();
    const back = await openByRoute();
    server.items = [summary("evt-2")];
    fireEvent.click(reloadButton());
    await screen.findByText("共 1 筆");
    panel().focus();

    back();

    expect(document.activeElement).toBe(list());
  });

  it("焦點在明細之外時按上一頁不搶焦點", async () => {
    startServer();
    const back = await openByRoute();
    leave();
    const elsewhere = document.activeElement;

    back();

    expect(document.activeElement).toBe(elsewhere);
  });
});
