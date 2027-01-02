import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { describe, expect, it, vi } from "vitest";

import { App } from "./App";
import type { DispositionRequest, EventDetail, EventStatus, EventSummary } from "./api/types";
import { DispositionProvider, useDispositions } from "./dispositions";

const summaryOf = (eventId: string, status: EventStatus = "pending"): EventSummary => ({
  event_id: eventId,
  batch_id: "batch-1",
  event_type: "dark_target",
  status,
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
});

const A = "evt-000000000000000a";
const B = "evt-000000000000000b";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
}

interface Held {
  eventId: string;
  request: DispositionRequest;
  resolve: (response: Response) => void;
}

/** 處置請求一律暫停，由測試決定何時以何種結果回應 */
function startServer() {
  const statuses: Record<string, EventStatus> = { [A]: "pending", [B]: "pending" };
  const held: Held[] = [];
  const heldDetails: (() => void)[] = [];
  const server = {
    posted: held,
    listCount: 0,
    detailCounts: { [A]: 0, [B]: 0 } as Record<string, number>,
    /** 為 true 時，之後的明細請求要等 releaseDetails 才回應 */
    holdDetails: false,
    failDetails: false,
    releaseDetails: () =>
      act(async () => {
        server.holdDetails = false;
        heldDetails.splice(0).forEach((release) => release());
      }),
    succeed: (index = 0) =>
      act(async () => {
        const { eventId, request, resolve } = held[index];
        statuses[eventId] = request.status;
        resolve(json({}, 201));
      }),
    /** 事件已由他處改為 status，本次處置回覆衝突 */
    conflict: (status: EventStatus, index = 0) =>
      act(async () => {
        const { eventId, resolve } = held[index];
        statuses[eventId] = status;
        resolve(json({ error: { code: "event_status_conflict", message: "conflict" } }, 409));
      }),
    fail: (index = 0) =>
      act(async () => held[index].resolve(json({ error: { code: "x", message: "寫入失敗" } }, 500))),
    timeout: (index = 0) =>
      act(async () =>
        held[index].resolve(
          json(
            {
              error: {
                code: "upstream_timeout",
                message: "後端處理逾時，操作可能仍在執行；重送前請先確認結果。",
              },
            },
            504,
          ),
        ),
      ),
  };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (init.method === "POST") {
      const eventId = url.split("/")[3];
      const request = JSON.parse(String(init.body)) as DispositionRequest;
      return new Promise<Response>((resolve) => held.push({ eventId, request, resolve }));
    }
    if (url.startsWith("/api/events/")) {
      const eventId = url.slice("/api/events/".length);
      server.detailCounts[eventId] += 1;
      // 回應內容以請求當下為準，才能分辨寫入前後讀到的明細
      const detail: EventDetail = {
        ...summaryOf(eventId, statuses[eventId]),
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
      if (server.holdDetails) {
        await new Promise<void>((resolve) => heldDetails.push(resolve));
      }
      if (server.failDetails) {
        return json({ error: { code: "x", message: "明細暫停" } }, 500);
      }
      return json(detail);
    }
    if (url.startsWith("/api/events")) {
      server.listCount += 1;
      const items = [A, B].map((id) => summaryOf(id, statuses[id]));
      return json({ items, total: items.length });
    }
    return json({ items: [], total: 0 });
  });
  return server;
}

function renderAt(hash: string) {
  window.location.hash = hash;
  // 與 main.tsx 一致：effect 重複掛載下，訂閱與未顯示結果的處理仍須正確
  render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

const panel = () => screen.getByRole("region", { name: "事件明細" });
const openEvent = (eventId: string) =>
  fireEvent.click(screen.getByRole("button", { name: new RegExp(`檢視 .*${eventId}`) }));
const closePanel = () => fireEvent.click(screen.getByRole("button", { name: "關閉明細" }));
const submitButton = () => screen.getByRole<HTMLButtonElement>("button", { name: /^送出/ });
const note = () => screen.getByRole<HTMLTextAreaElement>("textbox", { name: /備註/ });
const radio = (name: string) => screen.getByRole<HTMLInputElement>("radio", { name });
const ariaDisabled = (element: Element) => element.getAttribute("aria-disabled");
const noticeRegion = () => screen.getByRole("status", { name: "處置結果通知" });
/** 重新整理或離開頁面時瀏覽器是否會先詢問 */
function warnsOnUnload() {
  const event = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
}
const noticeLinks = () => screen.queryAllByRole("link", { name: /^事件 evt-/ });
const noticeOf = (eventId: string) =>
  screen.getByRole("link", { name: `事件 ${eventId}` }).closest("p") as HTMLElement;

async function formReady(eventId: string) {
  await waitFor(() => expect(within(panel()).getByText(eventId)).toBeDefined());
}

function fillAndSubmit(text: string) {
  fireEvent.click(radio("誤報"));
  fireEvent.change(note(), { target: { value: text } });
  fireEvent.click(submitButton());
}

/** 由網址開啟事件：不像「檢視」會移動焦點，之後焦點若被搶走只可能來自殘留的通知開啟要求 */
async function openByUrl(eventId: string) {
  if (window.location.hash !== "#/events") {
    window.location.hash = "#/events";
    await waitFor(() => expect(screen.queryByRole("region", { name: "事件明細" })).toBeNull());
  }
  window.location.hash = `#/events/${eventId}`;
  await formReady(eventId);
}

/** 開啟事件清單、送出 A 的處置並停在送出中 */
async function submitA(hash = "#/events") {
  const server = startServer();
  renderAt(hash);
  await screen.findByText("共 2 筆");
  if (hash === "#/events") {
    openEvent(A);
  }
  await formReady(A);
  fillAndSubmit("A 的備註");
  expect(server.posted).toHaveLength(1);
  return server;
}

async function switchToB() {
  openEvent(B);
  await formReady(B);
}

describe("表單不在畫面上時的處置結果", () => {
  it.each([
    ["成功", "succeed", /成功：已記錄處置：誤報/, 1],
    ["失敗", "fail", /處置送出失敗：寫入失敗/, 0],
    ["結果不明", "timeout", /無法確認處置是否已寫入：後端處理逾時/, 1],
  ] as const)("改看 B 後 A %s：通知指名 A，B 不受影響", async (_name, result, text, reloads) => {
    const server = await submitA();
    await switchToB();
    fireEvent.click(radio("已確認"));
    fireEvent.change(note(), { target: { value: "B 的備註" } });
    const listCount = server.listCount;
    const detailCount = server.detailCounts[B];

    await server[result]();

    const notice = noticeOf(A);
    expect(notice.textContent).toMatch(text);
    // 表單已經不在，不可宣稱輸入保留
    expect(notice.textContent).not.toContain("已保留");
    expect(within(notice).getByRole("link").getAttribute("href")).toBe(`#/events/${A}`);
    expect(within(panel()).queryByText(text)).toBeNull();
    expect(note().value).toBe("B 的備註");
    expect(ariaDisabled(note())).toBe("false");
    expect(note().readOnly).toBe(false);
    expect(radio("已確認").checked).toBe(true);
    expect(ariaDisabled(submitButton())).toBe("false");
    expect(server.detailCounts[B]).toBe(detailCount);
    expect(server.listCount).toBe(listCount + reloads);
  });

  it("關閉明細後結果到達：通知指名 A", async () => {
    const server = await submitA();
    closePanel();

    await server.timeout();

    expect(noticeOf(A).textContent).toContain("無法確認處置是否已寫入");
  });

  it("切換到其他頁面後結果到達：該頁面顯示通知", async () => {
    const server = await submitA();
    fireEvent.click(screen.getByRole("link", { name: "資料管線" }));
    await screen.findByRole("heading", { name: "資料管線" });

    await server.succeed();

    expect(noticeOf(A).textContent).toContain("已記錄處置：誤報");
  });

  it("多則通知並存，可個別關閉", async () => {
    const server = await submitA();
    await switchToB();
    fillAndSubmit("B 的備註");
    closePanel();

    await server.fail(0);
    await server.succeed(1);

    expect(noticeLinks().map((link) => link.textContent)).toEqual([`事件 ${A}`, `事件 ${B}`]);
    fireEvent.click(screen.getByRole("button", { name: `關閉事件 ${A} 的通知` }));
    expect(noticeLinks().map((link) => link.textContent)).toEqual([`事件 ${B}`]);
    // 焦點移到剩下的通知；沒有通知後移到頁面主要內容
    expect(document.activeElement).toBe(screen.getByRole("link", { name: `事件 ${B}` }));
    fireEvent.click(screen.getByRole("button", { name: `關閉事件 ${B} 的通知` }));
    expect(document.activeElement).toBe(screen.getByRole("main"));
  });

  it("關閉清單末端的通知時焦點移到前一則", async () => {
    const server = await submitA();
    await switchToB();
    fillAndSubmit("B 的備註");
    closePanel();
    await server.fail(0);
    await server.fail(1);

    fireEvent.click(screen.getByRole("button", { name: `關閉事件 ${B} 的通知` }));

    expect(document.activeElement).toBe(screen.getByRole("link", { name: `事件 ${A}` }));
  });

  it("通知區在結果到達前就存在且為空", async () => {
    const server = await submitA();
    closePanel();
    const region = noticeRegion();
    expect(region.textContent).toBe("");

    await server.fail();

    expect(noticeRegion()).toBe(region);
    expect(region.textContent).toContain("處置送出失敗");
  });

  it("表單仍在畫面上時，結果只顯示在表單", async () => {
    const server = await submitA();

    await server.succeed();

    expect(await within(panel()).findByText(/已記錄處置：誤報/)).toBeDefined();
    expect(noticeLinks()).toHaveLength(0);
  });
});

describe("啟動通知開啟事件", () => {
  it("網址已是 A、畫面選取 B 時仍開啟 A", async () => {
    const server = await submitA(`#/events/${A}`);
    await switchToB();
    await server.fail();

    fireEvent.click(screen.getByRole("link", { name: `事件 ${A}` }));

    await formReady(A);
    expect(window.location.hash).toBe(`#/events/${A}`);
    expect(document.activeElement).toBe(panel());
  });

  it("A 的明細已開啟時，焦點移到明細", async () => {
    const server = await submitA(`#/events/${A}`);
    closePanel();
    await server.fail();
    openEvent(A);
    await formReady(A);

    fireEvent.click(screen.getByRole("link", { name: `事件 ${A}` }));

    expect(document.activeElement).toBe(panel());
  });

  it.each(["ctrlKey", "metaKey", "shiftKey", "altKey"])(
    "按住 %s 點通知不開啟事件，之後自行開啟時也不搶焦點",
    async (modifier) => {
      // 網址已是 A，點連結不會換頁，畫面的任何改變都只來自通知的處理
      const server = await submitA(`#/events/${A}`);
      await switchToB();
      await server.fail();

      fireEvent.click(screen.getByRole("link", { name: `事件 ${A}` }), { [modifier]: true });
      // jsdom 不理會修飾鍵，仍會非同步跟隨連結；先讓它完成，才不會蓋掉後面設定的網址
      await act(() => new Promise<void>((resolve) => setTimeout(resolve)));

      expect(within(panel()).getByText(B)).toBeDefined();
      const view = screen.getByRole("button", { name: new RegExp(`檢視 .*${A}`) });
      view.focus();
      await openByUrl(A);
      expect(document.activeElement).toBe(view);
    },
  );

  it("未經通知開啟事件時不搶焦點", async () => {
    const server = await submitA();
    await server.fail();
    const view = screen.getByRole("button", { name: new RegExp(`檢視 .*${B}`) });
    view.focus();

    await openByUrl(B);

    expect(document.activeElement).toBe(view);
  });

  it("網址已是 A、明細已關閉時仍開啟 A", async () => {
    const server = await submitA(`#/events/${A}`);
    closePanel();
    await server.fail();

    fireEvent.click(screen.getByRole("link", { name: `事件 ${A}` }));

    await formReady(A);
    expect(document.activeElement).toBe(panel());
  });

  it("在其他頁面啟動通知會前往該事件", async () => {
    const server = await submitA();
    fireEvent.click(screen.getByRole("link", { name: "資料管線" }));
    await screen.findByRole("heading", { name: "資料管線" });
    await server.fail();

    fireEvent.click(screen.getByRole("link", { name: `事件 ${A}` }));

    await screen.findByRole("region", { name: "事件明細" });
    await formReady(A);
    expect(window.location.hash).toBe(`#/events/${A}`);
    expect(document.activeElement).toBe(panel());
  });
});

describe("送出中重新開啟事件", () => {
  async function reopenA() {
    const server = await submitA();
    await switchToB();
    openEvent(A);
    return server;
  }

  it("表單停用且帶回送出內容，無法送出第二次", async () => {
    const server = await reopenA();
    await formReady(A);

    expect(ariaDisabled(submitButton())).toBe("true");
    expect(ariaDisabled(note())).toBe("true");
    expect(note().readOnly).toBe(true);
    expect(note().value).toBe("A 的備註");
    expect(radio("誤報").checked).toBe(true);
    expect(ariaDisabled(radio("誤報"))).toBe("true");
    fireEvent.click(radio("已確認"));
    expect(radio("已確認").checked).toBe(false);
    expect(radio("誤報").checked).toBe(true);
    fireEvent.click(submitButton());
    fireEvent.submit(submitButton().closest("form") as HTMLFormElement);
    expect(server.posted).toHaveLength(1);
  });

  it("結果到達且明細重新載入後才解除停用，結果顯示在表單而非通知", async () => {
    const server = await reopenA();
    await formReady(A);
    const detailCount = server.detailCounts[A];
    server.holdDetails = true;

    await server.timeout();

    expect(server.detailCounts[A]).toBe(detailCount + 1);
    expect(note().readOnly).toBe(true);
    expect(ariaDisabled(submitButton())).toBe("true");
    fireEvent.click(submitButton());
    expect(server.posted).toHaveLength(1);
    await server.releaseDetails();
    expect(within(panel()).getByText(/無法確認處置是否已寫入.*輸入已保留/)).toBeDefined();
    expect(note().readOnly).toBe(false);
    expect(note().value).toBe("A 的備註");
    expect(ariaDisabled(submitButton())).toBe("false");
    expect(noticeLinks()).toHaveLength(0);
  });

  it("成功後表單清空並顯示最新狀態", async () => {
    const server = await reopenA();
    await formReady(A);

    await server.succeed();

    expect(await within(panel()).findByText(/已記錄處置：誤報/)).toBeDefined();
    await waitFor(() => expect(screen.queryByRole("radio", { name: "誤報" })).toBeNull());
    expect(note().value).toBe("");
    expect(noticeLinks()).toHaveLength(0);
  });

  it("單純失敗也先重新載入明細才解除停用", async () => {
    const server = await reopenA();
    await formReady(A);
    server.holdDetails = true;

    await server.fail();

    expect(note().readOnly).toBe(true);
    expect(ariaDisabled(submitButton())).toBe("true");
    fireEvent.click(submitButton());
    expect(server.posted).toHaveLength(1);
    await server.releaseDetails();
    expect(within(panel()).getByText(/處置送出失敗：寫入失敗/)).toBeDefined();
    expect(note().readOnly).toBe(false);
  });

  it("重新載入失敗時維持停用，重試成功後才開放", async () => {
    const server = await reopenA();
    await formReady(A);
    server.failDetails = true;

    await server.timeout();

    expect(await within(panel()).findByText(/明細暫停/)).toBeDefined();
    expect(note().readOnly).toBe(true);
    expect(ariaDisabled(submitButton())).toBe("true");
    fireEvent.click(submitButton());
    expect(server.posted).toHaveLength(1);
    server.failDetails = false;
    fireEvent.click(within(panel()).getByRole("button", { name: "重試" }));
    await waitFor(() => expect(note().readOnly).toBe(false));
    expect(ariaDisabled(submitButton())).toBe("false");
  });

  it("明細尚未載入完結果就到達時，表單載入後顯示最新狀態與結果", async () => {
    const server = await submitA();
    await switchToB();
    server.holdDetails = true;
    openEvent(A);

    await server.succeed();
    await server.releaseDetails();

    await formReady(A);
    expect(await within(panel()).findByText(/已記錄處置：誤報/)).toBeDefined();
    expect(screen.queryByRole("radio", { name: "誤報" })).toBeNull();
    expect(noticeLinks()).toHaveLength(0);
  });

  it("結果到達但明細尚未載入就關閉：改以通知呈現", async () => {
    const server = await submitA();
    await switchToB();
    server.holdDetails = true;
    openEvent(A);
    await server.timeout();
    expect(noticeLinks()).toHaveLength(0);

    closePanel();

    expect(noticeOf(A).textContent).toContain("無法確認處置是否已寫入");
  });

  it("明細載入失敗時仍顯示處置結果", async () => {
    const server = await submitA();
    await switchToB();
    server.failDetails = true;
    openEvent(A);
    await screen.findByText(/明細暫停/);

    await server.timeout();

    const message = await within(panel()).findByText(/無法確認處置是否已寫入/);
    expect(message.textContent).toContain("請按「重試」");
    expect(message.textContent).not.toContain("請開啟事件");
  });
});

describe("表單的 live region", () => {
  const formRegion = () =>
    within(panel())
      .getByRole("heading", { name: "人工處置" })
      .parentElement?.querySelector('[role="status"]') as HTMLElement;

  it("送出前就存在且為空，結果填入同一個區塊", async () => {
    const server = startServer();
    renderAt(`#/events/${A}`);
    await formReady(A);
    const region = formRegion();
    expect(region.textContent).toBe("");

    fillAndSubmit("");
    expect(region.textContent).toBe("");
    await server.succeed();

    expect(formRegion()).toBe(region);
    expect(region.textContent).toContain("已記錄處置");
  });

  it("掛載時就已有結果的表單，仍先插入空的區塊再填入", async () => {
    const server = await submitA();
    await switchToB();
    server.holdDetails = true;
    openEvent(A);
    await server.succeed();
    const records: MutationRecord[] = [];
    const observer = new MutationObserver((list) => records.push(...list));
    observer.observe(panel(), { childList: true, subtree: true });

    await server.releaseDetails();
    await within(panel()).findByText(/已記錄處置/);
    records.push(...observer.takeRecords());
    observer.disconnect();

    // 區塊若帶著文字一起插入，就不會有「對已在畫面上的區塊新增子節點」的紀錄
    const region = formRegion();
    expect(records.some((item) => item.target === region && item.addedNodes.length > 0)).toBe(true);
  });
});

describe("送出中的保護", () => {
  it("結果到達前離開頁面會先詢問，之後不再詢問", async () => {
    const server = startServer();
    renderAt(`#/events/${A}`);
    await formReady(A);
    expect(warnsOnUnload()).toBe(false);

    fillAndSubmit("");
    expect(warnsOnUnload()).toBe(true);
    closePanel();
    expect(warnsOnUnload()).toBe(true);

    await server.fail();
    expect(warnsOnUnload()).toBe(false);
  });

  it("畫面更新前的連續兩次送出只發出一個請求", () => {
    const server = startServer();
    const request: DispositionRequest = {
      status: "confirmed",
      expected_status: "pending",
      operator_role: "duty_operator",
      note: "",
    };
    function Twice() {
      const { submit } = useDispositions();
      return (
        <button
          type="button"
          onClick={() => {
            submit(A, request);
            submit(A, request);
          }}
        >
          連送
        </button>
      );
    }
    render(
      <DispositionProvider>
        <Twice />
      </DispositionProvider>,
    );

    act(() => screen.getByRole("button", { name: "連送" }).click());

    expect(server.posted).toHaveLength(1);
  });
});

describe("送出中的鍵盤焦點", () => {
  it.each([
    ["送出按鈕", submitButton],
    ["處置結果選項", () => radio("誤報")],
    ["備註", note],
  ] as const)("%s在送出、重新載入到完成之間保有焦點", async (_name, control) => {
    const server = startServer();
    renderAt(`#/events/${A}`);
    await formReady(A);
    fireEvent.click(radio("誤報"));
    fireEvent.change(note(), { target: { value: "備註" } });
    const element: HTMLElement = control();
    const form = element.closest("form") as HTMLFormElement;
    element.focus();
    const expectState = (blocked: "true" | "false") => {
      expect(control()).toBe(element);
      expect(document.activeElement).toBe(element);
      // 停用的元素在瀏覽器會失去焦點，jsdom 不會模擬，須直接檢查
      expect(element.matches(":disabled")).toBe(false);
      expect(ariaDisabled(element)).toBe(blocked);
    };
    const tryAgain = () => {
      fireEvent.click(submitButton());
      fireEvent.submit(form);
      fireEvent.click(radio("已確認"));
      expect(server.posted).toHaveLength(1);
      expect(radio("誤報").checked).toBe(true);
    };
    server.holdDetails = true;

    fireEvent.submit(form);
    expectState("true");
    tryAgain();

    // 結果不明會重新載入明細，完成前仍不可送出
    await server.timeout();
    expectState("true");
    tryAgain();

    await server.releaseDetails();
    await waitFor(() => expectState("false"));
  });
});

describe("消失的控制項", () => {
  async function submitFocused(control: () => HTMLElement) {
    const server = startServer();
    renderAt(`#/events/${A}`);
    await formReady(A);
    fireEvent.click(radio("誤報"));
    const element = control();
    element.focus();
    fireEvent.submit(element.closest("form") as HTMLFormElement);
    return { server, element };
  }

  it.each(["成功", "衝突"])("處置%s後焦點所在的選項移除時，焦點移到事件明細", async (result) => {
    const { server, element } = await submitFocused(() => radio("誤報"));

    await (result === "成功" ? server.succeed() : server.conflict("false_positive"));

    await waitFor(() => expect(element.isConnected).toBe(false));
    expect(document.activeElement).toBe(panel());
  });

  it.each([
    ["送出按鈕", submitButton],
    ["備註", note],
  ] as const)("處置成功後焦點留在%s", async (_name, control) => {
    const { server, element } = await submitFocused(control);

    await server.succeed();

    await waitFor(() => expect(screen.queryByRole("radio", { name: "誤報" })).toBeNull());
    expect(document.activeElement).toBe(element);
  });

  it("明細的「重試」消失後焦點留在事件明細", async () => {
    const server = startServer();
    server.failDetails = true;
    renderAt(`#/events/${A}`);
    const retry = await screen.findByRole("button", { name: "重試" });
    server.failDetails = false;
    server.holdDetails = true;
    retry.focus();

    fireEvent.click(retry);

    expect(retry.isConnected).toBe(false);
    expect(document.activeElement).toBe(panel());
    await server.releaseDetails();
    await formReady(A);
    expect(document.activeElement).toBe(panel());
  });
});

describe("切換事件時的狀態列", () => {
  it("新明細的狀態列先以空白插入，之後才填入文字", async () => {
    const server = startServer();
    renderAt(`#/events/${A}`);
    await formReady(A);
    server.holdDetails = true;
    const records: MutationRecord[] = [];
    const observer = new MutationObserver((list) => records.push(...list));
    observer.observe(panel(), { childList: true, subtree: true });

    openEvent(B);

    const status = await within(panel()).findByText("事件明細載入中…");
    records.push(...observer.takeRecords());
    observer.disconnect();
    // 帶著文字一起插入的區塊，不會有「對該區塊新增子節點」的紀錄
    expect(records.some((item) => item.target === status && item.addedNodes.length > 0)).toBe(true);
    await server.releaseDetails();
  });
});
