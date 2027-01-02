import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode, type ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import type {
  CorrelationEvidence,
  DispositionRecord,
  DispositionRequest,
  EventDetail,
  EventSummary,
  RecordTrace,
} from "../api/types";
import { App } from "../App";
import { DispositionProvider } from "../dispositions";
import { RoleProvider, useRole } from "../role";
import { EventsPage } from "./EventsPage";

const summary: EventSummary = {
  event_id: "evt-1",
  batch_id: "batch-1",
  event_type: "dark_target",
  status: "pending",
  mmsi: null,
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

const trace: RecordTrace = {
  raw_id: "raw-1",
  batch_id: "batch-1",
  source: "rf",
  content_hash: "hash-1",
  received_at: "2026-01-01T00:00:05Z",
  reported_time: "2026-01-01T00:00:02Z",
  event_time: "2026-01-01T00:00:00Z",
  clock_offset_ms: 2000,
  late_arrival: false,
  station_id: "station-1",
  lat: 10,
  lon: 20,
  position_uncertainty_m: 300,
  normalized_json: '{"detection_id":"det-1"}',
  raw_payload: "<b>原文</b>",
};

const unmatched: CorrelationEvidence = {
  correlation_id: "cor-1",
  role: "subject",
  kind: "rf_ais",
  status: "unmatched",
  mmsi: null,
  candidate_count: 0,
  time_delta_ms: null,
  distance_m: null,
  gate_m: 1500,
  confidence: null,
  confidence_level: null,
  components: [],
  fingerprint_mmsi: null,
  fingerprint_support: 0,
  fingerprint_share: null,
  is_current: true,
  anchor: trace,
  matched: null,
};

const darkTarget: EventDetail = {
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
  correlations: [unmatched],
  correlations_total: 1,
  dispositions: [],
  data_version: 1,
};

interface Posted {
  url: string;
  body: DispositionRequest;
}

interface Server {
  detail: EventDetail;
  listUrls: string[];
  detailCount: number;
  posted: Posted[];
  /** 回傳處置請求的回應；預設為成功並更新假資料 */
  respond: (request: DispositionRequest) => Promise<Response>;
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
}

function record(server: Server, request: DispositionRequest) {
  const disposition = {
    disposition_id: "dsp-1",
    event_id: server.detail.event_id,
    previous_status: server.detail.status,
    new_status: request.status,
    operator_role: request.operator_role,
    note: request.note,
    disposed_at: "2026-01-01T01:00:00Z",
    evidence_json: '{"version":1}',
    evidence_json_omitted: false,
    evidence_changed: false,
  };
  server.detail = { ...server.detail, status: request.status, dispositions: [disposition] };
  return json({ event: { ...summary, status: request.status }, disposition });
}

function startServer(detail: EventDetail = darkTarget): Server {
  const server: Server = {
    detail,
    listUrls: [],
    detailCount: 0,
    posted: [],
    respond: async (request) => record(server, request),
  };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (init.method === "POST") {
      const body = JSON.parse(String(init.body)) as DispositionRequest;
      server.posted.push({ url, body });
      return server.respond(body);
    }
    if (url.startsWith("/api/events/")) {
      server.detailCount += 1;
      return json(server.detail);
    }
    server.listUrls.push(url);
    return json({ items: [{ ...summary, status: server.detail.status }], total: 1 });
  });
  return server;
}

function RoleSwitch() {
  const { setRole } = useRole();
  return (
    <button type="button" onClick={() => setRole("data_engineer")}>
      切換角色
    </button>
  );
}

function Providers({ children }: { children: ReactNode }) {
  return (
    <RoleProvider>
      <DispositionProvider>{children}</DispositionProvider>
    </RoleProvider>
  );
}

async function openDetail() {
  render(
    <Providers>
      <RoleSwitch />
      <EventsPage />
    </Providers>,
  );
  fireEvent.click(await screen.findByRole("button", { name: /檢視 .*evt-1/ }));
  const panel = await screen.findByRole("region", { name: "事件明細" });
  await within(panel).findByText("人工處置");
  return panel;
}

function fillForm(outcome: string, note: string) {
  fireEvent.click(screen.getByRole("radio", { name: outcome }));
  fireEvent.change(screen.getByRole("textbox", { name: /備註/ }), { target: { value: note } });
}

const submitButton = () => screen.getByRole<HTMLButtonElement>("button", { name: /送出/ });
const noteValue = () => screen.getByRole<HTMLTextAreaElement>("textbox", { name: /備註/ }).value;

describe("事件清單", () => {
  it("清單、選取、處置到稽核紀錄的完整流程", async () => {
    const server = startServer();
    const panel = await openDetail();
    fireEvent.click(screen.getByRole("button", { name: "切換角色" }));
    expect(within(panel).getByText("將以資料工程師身分記錄（示範角色）")).toBeDefined();
    expect(submitButton().getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(submitButton());
    expect(server.posted).toEqual([]);
    expect(screen.queryAllByRole("radio", { checked: true })).toHaveLength(0);
    const listCount = server.listUrls.length;

    fillForm("已確認", "目視確認");
    fireEvent.click(submitButton());

    expect(await within(panel).findByText(/已記錄處置：已確認/)).toBeDefined();
    expect(server.posted).toEqual([
      {
        url: "/api/events/evt-1/disposition",
        body: {
          status: "confirmed",
          expected_status: "pending",
          operator_role: "data_engineer",
          note: "目視確認",
        },
      },
    ]);
    const audit = await within(panel).findByRole("table", { name: "處置紀錄（新到舊）" });
    expect(within(audit).getByText("待確認 → 已確認")).toBeDefined();
    expect(within(audit).getByText("資料工程師")).toBeDefined();
    expect(within(audit).getByText("目視確認")).toBeDefined();
    // 目前狀態不再列為可選的處置
    expect(screen.queryByRole("radio", { name: "已確認" })).toBeNull();
    expect(server.listUrls).toHaveLength(listCount + 1);
    const list = screen.getAllByRole("table")[0];
    await waitFor(() => expect(within(list).getByText("已確認")).toBeDefined());
  });

  it("變更篩選條件會帶參數重新查詢", async () => {
    const server = startServer();
    render(<EventsPage />, { wrapper: Providers });
    await screen.findByText("共 1 筆");
    expect(server.listUrls).toEqual(["/api/events?limit=200&offset=0"]);

    fireEvent.change(screen.getByRole("combobox", { name: "事件類型" }), {
      target: { value: "ais_gap" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: "事件狀態" }), {
      target: { value: "monitoring" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: "顯示已失效事件" }));

    await waitFor(() =>
      expect(server.listUrls.at(-1)).toBe(
        "/api/events?type=ais_gap&status=monitoring&include_superseded=true&limit=200&offset=0",
      ),
    );
  });

  it("空清單提示先匯入資料，超過回傳筆數時兩個數字都顯示", async () => {
    vi.stubGlobal("fetch", async () => json({ items: [], total: 0 }));
    const view = render(<EventsPage />, { wrapper: Providers });
    expect(await screen.findByText(/請先匯入資料/)).toBeDefined();
    view.unmount();

    vi.stubGlobal("fetch", async () => json({ items: [summary], total: 7 }));
    render(<EventsPage />, { wrapper: Providers });
    expect(await screen.findByText("顯示 1 筆，共 7 筆")).toBeDefined();
  });

  it("清單載入失敗時顯示錯誤", async () => {
    vi.stubGlobal("fetch", async () => json({ error: { code: "x", message: "服務忙碌" } }, 500));
    render(<EventsPage />, { wrapper: Providers });
    expect((await screen.findByRole("alert")).textContent).toContain("服務忙碌");
  });

  it("狀態衝突時重新載入明細與清單、保留備註，且不斷言是他人變更", async () => {
    const server = startServer();
    server.respond = async () => {
      server.detail = { ...server.detail, status: "monitoring" };
      return json({ error: { code: "event_status_conflict", message: "conflict" } }, 409);
    };
    const panel = await openDetail();
    const detailCount = server.detailCount;
    const listCount = server.listUrls.length;

    fillForm("誤報", "保留這段");
    fireEvent.click(submitButton());

    expect(
      await within(panel).findByText(/可能是他人處置，或先前送出的處置其實已寫入），本次處置未寫入/),
    ).toBeDefined();
    await waitFor(() => expect(screen.queryByRole("radio", { name: "持續觀察" })).toBeNull());
    expect(server.detailCount).toBeGreaterThan(detailCount);
    expect(server.listUrls).toHaveLength(listCount + 1);
    const list = screen.getAllByRole("table")[0];
    await waitFor(() => expect(within(list).getByText("持續觀察")).toBeDefined());
    expect(noteValue()).toBe("保留這段");
    expect(submitButton().getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(submitButton());
    expect(server.posted).toHaveLength(1);
  });

  it("其他錯誤顯示訊息並保留輸入，不重新載入", async () => {
    const server = startServer();
    server.respond = async () => json({ error: { code: "x", message: "寫入失敗" } }, 500);
    const panel = await openDetail();
    const detailCount = server.detailCount;
    const listCount = server.listUrls.length;

    fillForm("誤報", "稍後再試");
    fireEvent.click(submitButton());

    expect(await within(panel).findByText(/處置送出失敗：寫入失敗/)).toBeDefined();
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "誤報" }).checked).toBe(true);
    expect(noteValue()).toBe("稍後再試");
    expect(server.detailCount).toBe(detailCount);
    expect(server.listUrls).toHaveLength(listCount);
  });

  it.each([
    ["network_error", () => Promise.reject(new TypeError("offline"))],
    ["invalid_response", () => Promise.resolve(new Response("<html>", { status: 502 }))],
    [
      "upstream_unavailable",
      () =>
        Promise.resolve(
          new Response(
            '{"error":{"code":"upstream_unavailable","message":"後端服務暫時無法連線。"}}',
            { status: 502 },
          ),
        ),
    ],
    [
      "upstream_timeout",
      () =>
        Promise.resolve(
          new Response(
            '{"error":{"code":"upstream_timeout","message":"後端處理逾時，操作可能仍在執行；重送前請先確認結果。"}}',
            {
              status: 504,
            },
          ),
        ),
    ],
    [
      "internal_error",
      () =>
        Promise.resolve(
          json({ error: { code: "internal_error", message: "伺服器發生未預期的錯誤" } }, 500),
        ),
    ],
    // fetch 回傳非 Response 時，client 拋出的不是 ApiError
    ["非 ApiError 的例外", () => Promise.resolve(undefined as unknown as Response)],
  ])("%s：結果不明，重新載入明細與清單並保留輸入", async (_code, respond) => {
    const server = startServer();
    server.respond = respond;
    const panel = await openDetail();
    const detailCount = server.detailCount;
    const listCount = server.listUrls.length;

    fillForm("誤報", "保留這段");
    fireEvent.click(submitButton());

    expect(await within(panel).findByText(/無法確認處置是否已寫入/)).toBeDefined();
    expect(within(panel).queryByText(/處置送出失敗/)).toBeNull();
    await waitFor(() => expect(server.detailCount).toBeGreaterThan(detailCount));
    expect(server.listUrls).toHaveLength(listCount + 1);
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "誤報" }).checked).toBe(true);
    expect(noteValue()).toBe("保留這段");
  });

  it("事件已失效的衝突會重新載入明細與清單並收起表單", async () => {
    const server = startServer();
    server.respond = async () => {
      server.detail = { ...server.detail, is_current: false };
      return json({ error: { code: "event_not_current", message: "事件已失效" } }, 409);
    };
    const panel = await openDetail();
    const listCount = server.listUrls.length;

    fillForm("誤報", "");
    fireEvent.click(submitButton());

    expect(await within(panel).findByText(/僅供查閱/)).toBeDefined();
    expect(within(panel).getByText(/處置送出失敗：事件已失效/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "送出處置" })).toBeNull();
    expect(server.listUrls).toHaveLength(listCount + 1);
  });

  it.each([
    ["送出按鈕", () => submitButton()],
    ["備註", () => screen.getByRole("textbox", { name: /備註/ })],
  ])("事件失效使表單收起時，%s的焦點移到事件明細", async (_name, control) => {
    const server = startServer();
    server.respond = async () => {
      server.detail = { ...server.detail, is_current: false };
      return json({ error: { code: "event_not_current", message: "事件已失效" } }, 409);
    };
    const panel = await openDetail();
    fillForm("誤報", "");
    const element = control();
    element.focus();

    fireEvent.submit(element.closest("form") as HTMLFormElement);

    await waitFor(() => expect(element.isConnected).toBe(false));
    expect(document.activeElement).toBe(panel);
  });

  it("切換事件不沿用上一筆的明細與備註", async () => {
    const other = { ...summary, event_id: "evt-2" };
    vi.stubGlobal("fetch", async (url: string) => {
      if (url.startsWith("/api/events?")) {
        return json({ items: [summary, other], total: 2 });
      }
      return json(url.endsWith("evt-2") ? { ...darkTarget, ...other } : darkTarget);
    });
    const panel = await openDetail();
    fillForm("誤報", "只屬於第一筆");

    fireEvent.click(screen.getByRole("button", { name: /檢視 .*evt-2/ }));
    expect(within(panel).queryByText("evt-1")).toBeNull();
    expect(screen.queryByDisplayValue("只屬於第一筆")).toBeNull();

    expect(await within(panel).findByText("evt-2")).toBeDefined();
    expect(noteValue()).toBe("");
    expect(screen.queryAllByRole("radio", { checked: true })).toHaveLength(0);
  });

  it("未達信任門檻的指紋歷史仍顯示筆數與占比", async () => {
    startServer({
      ...darkTarget,
      correlations: [{ ...unmatched, fingerprint_support: 1, fingerprint_share: 1 }],
    });
    const panel = await openDetail();
    expect(within(panel).getByText("歷史紀錄未達信任門檻，1 筆，占比 1.000")).toBeDefined();
  });

  it("快速連續送出只發出一個請求", async () => {
    const server = startServer();
    let finish: () => void = () => {};
    server.respond = (request) =>
      new Promise((resolve) => {
        finish = () => resolve(record(server, request));
      });
    const panel = await openDetail();

    fillForm("已確認", "");
    const form = submitButton().closest("form") as HTMLFormElement;
    fireEvent.submit(form);
    fireEvent.submit(form);
    fireEvent.click(submitButton());

    expect(server.posted).toHaveLength(1);
    expect(submitButton().getAttribute("aria-disabled")).toBe("true");
    finish();
    expect(await within(panel).findByText(/已記錄處置/)).toBeDefined();
    expect(server.posted).toHaveLength(1);
  });
});

describe("指定事件開啟", () => {
  it("不需點選即載入指定事件的明細", async () => {
    const server = startServer();
    render(<EventsPage initialEventId="evt-1" />, { wrapper: Providers });

    const panel = await screen.findByRole("region", { name: "事件明細" });
    expect(await within(panel).findByText("人工處置")).toBeDefined();
    expect(server.detailCount).toBe(1);
  });

  it("指定事件改變時切換選取，並保留篩選條件", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", async (url: string) => {
      if (url === "/api/ais-sources/status") {
        return json({ mode: "synthetic" });
      }
      urls.push(url);
      if (url.startsWith("/api/events/")) {
        return json({ ...darkTarget, event_id: url.slice("/api/events/".length) });
      }
      return json({ items: [summary], total: 1 });
    });
    const view = render(<EventsPage />, { wrapper: Providers });
    fireEvent.click(await screen.findByRole("checkbox", { name: "顯示已失效事件" }));

    view.rerender(<EventsPage initialEventId="evt-0a" />);
    const panel = await screen.findByRole("region", { name: "事件明細" });
    expect(await within(panel).findByText("evt-0a")).toBeDefined();

    view.rerender(<EventsPage initialEventId="evt-0b" />);
    expect(await within(panel).findByText("evt-0b")).toBeDefined();

    view.rerender(<EventsPage />);
    expect(screen.queryByRole("region", { name: "事件明細" })).toBeNull();
    expect(
      screen.getByRole<HTMLInputElement>("checkbox", { name: "顯示已失效事件" }).checked,
    ).toBe(true);
    expect(urls).toContain("/api/events/evt-0b");
  });
});

describe("處置依據", () => {
  const snapshot = '{"confidence":0.8,"version":1}';
  const changedLabel = "處置後證據已變更";
  const unsupportedLabel = /現行資料已不再支持此事件/;

  const disposed: DispositionRecord = {
    disposition_id: "dsp-1",
    event_id: "evt-1",
    previous_status: "pending",
    new_status: "confirmed",
    operator_role: "duty_operator",
    note: "",
    disposed_at: "2026-01-01T01:00:00Z",
    evidence_json: snapshot,
    evidence_json_omitted: false,
    evidence_changed: false,
  };

  async function openAudit(evidence: Partial<DispositionRecord>, isCurrent = true) {
    startServer({
      ...darkTarget,
      status: "confirmed",
      is_current: isCurrent,
      dispositions: [{ ...disposed, ...evidence }],
    });
    const panel = await openDetail();
    return { panel, audit: within(panel).getByRole("table", { name: "處置紀錄（新到舊）" }) };
  }

  const statusLabels = ["證據未變更", changedLabel, "快照格式無法比對是否變更"];

  it.each([
    ["證據未變更", false, "證據未變更"],
    ["證據已變更", true, changedLabel],
    ["快照版本無法辨識", null, "快照格式無法比對是否變更"],
  ])("%s：只顯示對應標示，快照獨占整列並縮排呈現", async (_name, evidence_changed, label) => {
    const { panel, audit } = await openAudit({ evidence_changed });

    expect(statusLabels.filter((text) => within(audit).queryByText(text) !== null)).toEqual([
      label,
    ]);
    const shown = within(audit).getByText("處置當下的證據快照").closest("details");
    expect(shown?.querySelector("pre")?.textContent).toBe(
      '{\n  "confidence": 0.8,\n  "version": 1\n}',
    );
    expect(shown?.closest("td")?.colSpan).toBe(within(audit).getAllByRole("columnheader").length);
    expect(within(panel).queryByText(unsupportedLabel)).toBeNull();
  });

  it("沒有快照的舊紀錄明示未保存證據", async () => {
    const { audit } = await openAudit({ evidence_json: null, evidence_changed: null });

    expect(within(audit).getByText("未保存處置當下的證據")).toBeDefined();
    expect(within(audit).queryByText(changedLabel)).toBeNull();
    expect(within(audit).queryByText("處置當下的證據快照")).toBeNull();
  });

  it.each([
    ["證據已變更", true, changedLabel],
    ["快照版本無法辨識", null, "快照格式無法比對是否變更"],
  ])("未附上快照（%s）：仍顯示比對結果與快照去向", async (_name, evidence_changed, label) => {
    const { audit } = await openAudit({
      evidence_json: null,
      evidence_json_omitted: true,
      evidence_changed,
    });

    expect(statusLabels.filter((text) => within(audit).queryByText(text) !== null)).toEqual([
      label,
    ]);
    expect(within(audit).getByText("較舊處置的證據快照未隨明細回傳。")).toBeDefined();
    expect(within(audit).getByRole("button", { name: /^載入快照/ })).toBeDefined();
    expect(within(audit).queryByText("未保存處置當下的證據")).toBeNull();
    expect(within(audit).queryByText("處置當下的證據快照")).toBeNull();
  });

  it("重跑後不再成立的事件標示現行資料已不支持", async () => {
    const { panel, audit } = await openAudit({ evidence_changed: true }, false);

    expect(within(panel).getByText(unsupportedLabel)).toBeDefined();
    expect(within(audit).getByText(changedLabel)).toBeDefined();
  });
});

describe("事件明細", () => {
  it("關聯紀錄與佐證超量時顯示已載入筆數、總數與載入按鈕", async () => {
    startServer({
      ...darkTarget,
      event_type: "ais_gap",
      details: {
        kind: "ais_gap",
        duration_s: 2400,
        threshold_s: 1800,
        evidence: [{ raw_id: "raw-1", detection_id: "det-1", basis: "fingerprint" }],
        evidence_total: 250,
      },
      correlations_total: 251,
    });
    const panel = await openDetail();

    expect(within(panel).getByText("佐證：已載入 1／共 250 筆。")).toBeDefined();
    expect(within(panel).getByText(/關聯紀錄：已載入 1／共 251 筆/)).toBeDefined();
    expect(within(panel).getByRole("button", { name: "載入更多佐證" })).toBeDefined();
    expect(within(panel).getByRole("button", { name: "載入更多關聯紀錄" })).toBeDefined();
  });

  it("dark_target：無 AIS 候選、分類機率、原文以文字呈現", async () => {
    startServer();
    const panel = await openDetail();
    expect(within(panel).getByText(/沒有可配對的 AIS 候選/)).toBeDefined();
    expect(within(panel).getByRole("table", { name: "分類機率" })).toBeDefined();
    expect(within(panel).getByText("rule-baseline 1.0")).toBeDefined();
    expect(within(panel).getByText("<b>原文</b>")).toBeDefined();
    expect(within(panel).getByText("沒有相關的 AIS 軌跡片段。")).toBeDefined();
    expect(within(panel).queryByText(/已載入/)).toBeNull();
    expect(within(panel).queryByRole("button", { name: /載入更多/ })).toBeNull();
  });

  it("ais_gap：信心值組成與前後軌跡", async () => {
    startServer({
      ...darkTarget,
      event_type: "ais_gap",
      details: {
        kind: "ais_gap",
        duration_s: 2400,
        threshold_s: 1800,
        evidence: [{ raw_id: "raw-1", detection_id: "det-1", basis: "fingerprint" }],
        evidence_total: 1,
      },
      track_fragment: [
        {
          raw_id: "raw-2",
          event_time: "2026-01-01T00:00:00Z",
          lat: 10,
          lon: 20,
          sog: 8,
          cog: 90,
          side: "before",
        },
        {
          raw_id: "raw-3",
          event_time: "2026-01-01T00:40:00Z",
          lat: 10.1,
          lon: 20.1,
          sog: 8,
          cog: 90,
          side: "after",
        },
      ],
      correlations: [
        {
          ...unmatched,
          role: "evidence",
          status: "matched",
          confidence: 0.6,
          confidence_level: "medium",
          components: [{ name: "spatial", value: 0.8, weight: 0.5 }],
        },
      ],
    });
    const panel = await openDetail();
    expect(within(panel).getByText("0.600（中）")).toBeDefined();
    const components = within(panel).getByRole("table", { name: "信心值組成" });
    expect(within(components).getByText("0.400")).toBeDefined();
    expect(within(panel).getByText("射頻指紋相符")).toBeDefined();
    expect(within(panel).getByText("事件前")).toBeDefined();
    expect(within(panel).getByText("事件後")).toBeDefined();
    expect(within(panel).queryByText(/沒有可配對的 AIS 候選/)).toBeNull();
  });

  it("implausible_jump：ais_track 不計信心值；已失效事件不提供表單", async () => {
    startServer({
      ...darkTarget,
      event_type: "implausible_jump",
      is_current: false,
      details: {
        kind: "implausible_jump",
        implied_speed_kn: 120,
        speed_limit_kn: 25,
        distance_m: 5000,
        elapsed_s: 60,
        same_time_tolerance_m: null,
      },
      correlations: [{ ...unmatched, kind: "ais_track", status: "matched", matched: trace }],
    });
    const panel = await openDetail();
    expect(within(panel).getByText(/不計算信心值/)).toBeDefined();
    expect(within(panel).getByText("120 節")).toBeDefined();
    expect(within(panel).queryByText(/沒有可配對的 AIS 候選/)).toBeNull();
    expect(within(panel).queryByRole("table", { name: "信心值組成" })).toBeNull();
    expect(within(panel).getByText(/無法處置/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "送出處置" })).toBeNull();

    fireEvent.click(within(panel).getByRole("button", { name: "關閉明細" }));
    expect(screen.queryByRole("region", { name: "事件明細" })).toBeNull();
  });
});

describe("感測站異常事件", () => {
  const station: EventSummary = {
    ...summary,
    event_type: "station_degraded",
    station_id: "station-7",
    lat: null,
    lon: null,
    position_uncertainty_m: null,
  };
  const heartbeat: RecordTrace = {
    ...trace,
    source: "heartbeat",
    station_id: "station-7",
    lat: null,
    lon: null,
    position_uncertainty_m: null,
    normalized_json: "{}",
  };
  const opening: RecordTrace = { ...heartbeat, raw_id: "raw-hb1", raw_payload: "首筆心跳原文" };
  const closing: RecordTrace = { ...heartbeat, raw_id: "raw-hb2", raw_payload: "結束心跳原文" };

  function stationDetail(recovered: boolean, matched: RecordTrace | null): EventDetail {
    return {
      ...darkTarget,
      ...station,
      details: {
        kind: "station_degraded",
        // 沒有另一筆收尾心跳時，整段只有一筆異常心跳
        duration_s: matched === null ? 0 : 900,
        abnormal_heartbeats: matched === null ? 1 : 6,
        offline_heartbeats: matched === null ? 1 : 2,
        min_heartbeats: matched === null ? 1 : 3,
        max_buffered_records: 48,
        recovered,
      },
      correlations: [
        {
          ...unmatched,
          kind: "station_heartbeat",
          status: matched === null ? "unmatched" : "matched",
          candidate_count: matched === null ? 1 : 6,
          time_delta_ms: matched === null ? null : 900_000,
          gate_m: null,
          anchor: opening,
          matched,
        },
      ],
    };
  }

  const fact = (panel: HTMLElement, term: string) =>
    within(panel).getByText(term, { selector: "dt" }).nextElementSibling?.textContent;

  const evidenceOf = (panel: HTMLElement) =>
    within(panel).getByRole("article", { name: /感測站心跳紀錄/ });

  function expectNoPairingContent(panel: HTMLElement) {
    const evidence = evidenceOf(panel);
    expect(evidence.textContent).not.toMatch(/AIS|RF|MMSI|距離|配對/);
    expect(evidence.textContent).toContain("不計算信心值");
    expect(within(panel).queryByRole("table", { name: "信心值組成" })).toBeNull();
    expect(within(panel).queryByText("AIS 軌跡片段")).toBeNull();
    expect(within(panel).queryByText(/沒有可配對的/)).toBeNull();
  }

  it("清單以 MMSI／感測站欄顯示感測站編號、MMSI 或無", async () => {
    const items: EventSummary[] = [
      station,
      { ...summary, event_id: "evt-2", mmsi: "999000001" },
      { ...summary, event_id: "evt-3" },
    ];
    vi.stubGlobal("fetch", async () => json({ items, total: items.length }));
    render(<EventsPage />, { wrapper: Providers });
    await screen.findByText("共 3 筆");
    expect(screen.getByRole("columnheader", { name: "MMSI／感測站" })).toBeDefined();
    const identity = (id: string) =>
      screen.getByRole("button", { name: new RegExp(id) }).closest("tr")?.children[3].textContent;
    expect(identity("evt-1")).toBe("station-7");
    expect(identity("evt-2")).toBe("999000001");
    expect(identity("evt-3")).toBe("無");
  });

  it("顯示感測站判定依據與首筆、結束心跳原文", async () => {
    startServer(stationDetail(true, closing));
    const panel = await openDetail();
    expect(within(panel).queryByText("MMSI")).toBeNull();
    // 原始紀錄也有「感測站」「位置」欄，限定在事件摘要內查詢
    const overview = within(panel).getByText("事件編號").closest("dl") as HTMLElement;
    expect(fact(overview, "感測站")).toBe("station-7");
    expect(fact(overview, "位置")).toBe("無");
    // 證據區塊也有「異常心跳數」，限定在判定依據內查詢
    const basis = within(panel).getByText("恢復情形").closest("dl") as HTMLElement;
    expect(fact(basis, "異常持續時間")).toBe("15 分鐘");
    expect(fact(basis, "異常心跳數")).toBe("6");
    expect(fact(basis, "其中離線心跳數")).toBe("2");
    expect(fact(basis, "判定門檻（最少異常心跳數）")).toBe("3");
    expect(fact(basis, "最高緩衝筆數")).toBe("48 筆");
    expect(fact(basis, "恢復情形")).toBe("已恢復");
    const evidence = evidenceOf(panel);
    expect(fact(evidence, "異常心跳數")).toBe("6");
    expect(fact(evidence, "本批次首筆異常至收尾心跳")).toBe("15 分鐘");
    expect(within(evidence).getByText("異常心跳數涵蓋整段異常期間，不限於本批次。")).toBeDefined();
    expect(within(panel).getByText("本批次首筆異常心跳原始紀錄：raw-hb1")).toBeDefined();
    expect(within(panel).getByText("首筆心跳原文")).toBeDefined();
    expect(
      within(panel).getByText("收尾心跳（恢復心跳，或最後一筆異常心跳）原始紀錄：raw-hb2"),
    ).toBeDefined();
    expect(within(panel).getByText("結束心跳原文")).toBeDefined();
    expectNoPairingContent(panel);
  });

  it("未觀測到恢復但有收尾心跳時，列出最後一筆異常心跳", async () => {
    startServer(stationDetail(false, closing));
    const panel = await openDetail();
    const basis = within(panel).getByText("恢復情形").closest("dl") as HTMLElement;
    expect(fact(basis, "恢復情形")).toBe("未觀測到恢復（心跳中斷或資料結束）");
    expect(fact(evidenceOf(panel), "本批次首筆異常至收尾心跳")).toBe("15 分鐘");
    expect(
      within(panel).getByText("收尾心跳（恢復心跳，或最後一筆異常心跳）原始紀錄：raw-hb2"),
    ).toBeDefined();
    expect(within(panel).getByText("結束心跳原文")).toBeDefined();
    expect(within(panel).queryByText(/沒有另一筆可對照/)).toBeNull();
    expectNoPairingContent(panel);
  });

  it("收尾心跳即首筆異常心跳時仍可呈現並處置", async () => {
    const server = startServer(stationDetail(false, null));
    const panel = await openDetail();
    expect(within(panel).getByText("未觀測到恢復（心跳中斷或資料結束）")).toBeDefined();
    expect(within(panel).getByText("首筆心跳原文")).toBeDefined();
    const basis = within(panel).getByText("恢復情形").closest("dl") as HTMLElement;
    expect(fact(basis, "異常持續時間")).toBe("0 分鐘");
    const evidence = evidenceOf(panel);
    expect(fact(evidence, "異常心跳數")).toBe("1");
    expect(fact(evidence, "本批次首筆異常至收尾心跳")).toBe("無");
    expect(
      within(evidence).getByText("收尾心跳即為上列心跳，沒有另一筆可對照。"),
    ).toBeDefined();
    expect(within(panel).queryByText(/原始紀錄：raw-hb2/)).toBeNull();
    expectNoPairingContent(panel);

    fillForm("持續觀察", "通知維運");
    fireEvent.click(submitButton());

    expect(await within(panel).findByText(/已記錄處置：持續觀察/)).toBeDefined();
    expect(server.posted).toEqual([
      {
        url: "/api/events/evt-1/disposition",
        body: {
          status: "monitoring",
          expected_status: "pending",
          operator_role: "duty_operator",
          note: "通知維運",
        },
      },
    ]);
  });
});

describe("超出回應上限的內容", () => {
  function correlation(index: number): CorrelationEvidence {
    return {
      ...unmatched,
      correlation_id: `cor-${index}`,
      role: index === 1 ? "subject" : "evidence",
      anchor: { ...trace, raw_id: `raw-${index}` },
    };
  }

  function gapItem(index: number) {
    return { raw_id: `gap-${index}`, detection_id: `det-${index}`, basis: "nearby" as const };
  }

  /** 明細只附第一筆，其餘兩筆由分頁端點提供 */
  const crowded: EventDetail = {
    ...darkTarget,
    correlations: [correlation(1)],
    correlations_total: 3,
  };

  const crowdedGap: EventDetail = {
    ...darkTarget,
    event_type: "ais_gap",
    details: {
      kind: "ais_gap",
      duration_s: 2400,
      threshold_s: 1800,
      evidence: [gapItem(1)],
      evidence_total: 3,
    },
  };

  const omitted: DispositionRecord = {
    disposition_id: "dsp-1",
    event_id: "evt-1",
    previous_status: "pending",
    new_status: "confirmed",
    operator_role: "duty_operator",
    note: "",
    disposed_at: "2026-01-01T01:00:00Z",
    evidence_json: null,
    evidence_json_omitted: true,
    evidence_changed: false,
  };

  /**
   * findBy* 在 DOM 一出現就返回，StrictMode 的模擬重新掛載可能還沒執行；
   * 不先讓它跑完，隨後點擊發出的請求會被它的清除函式取消
   */
  const flushEffects = () => act(async () => {});

  interface Call {
    url: string;
    signal: AbortSignal;
    respond: (body: unknown, status?: number) => Promise<void>;
  }

  /** 後續讀取由測試決定何時回應；清單、明細與處置沿用 startServer */
  function startOverflowServer(detail: EventDetail) {
    const server = Object.assign(startServer(detail), {
      /** 設定後明細請求要等它完成才回應 */
      gate: null as Promise<void> | null,
      failDetail: false,
    });
    const base = globalThis.fetch;
    const calls: Call[] = [];
    vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
      if (!/\/(correlations|evidence|dispositions)(\?|\/)/.test(url)) {
        if (!url.startsWith("/api/events/") || init.method === "POST") {
          return base(url, init);
        }
        return Promise.resolve(server.gate).then(() =>
          server.failDetail
            ? json({ error: { code: "x", message: "服務忙碌" } }, 503)
            : base(url, init),
        );
      }
      return new Promise<Response>((resolve) => {
        calls.push({
          url,
          signal: init.signal as AbortSignal,
          respond: (body, status) => act(async () => resolve(json(body, status))),
        });
      });
    });
    return { server, calls };
  }

  async function openStrict(detail: EventDetail) {
    const context = startOverflowServer(detail);
    render(
      <StrictMode>
        <Providers>
          <EventsPage />
        </Providers>
      </StrictMode>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /檢視 .*evt-1/ }));
    const panel = await screen.findByRole("region", { name: "事件明細" });
    await within(panel).findByText("人工處置");
    await flushEffects();
    return { ...context, panel };
  }

  const more = () => screen.getByRole("button", { name: "載入更多關聯紀錄" });
  const correlationNames = () =>
    screen
      .queryAllByRole("article")
      .map((item) => item.getAttribute("aria-label")?.split(" ").at(-1));
  const progress = () => screen.getByRole("group", { name: "關聯紀錄載入進度" });

  it("逐頁接上關聯紀錄，載齊後收起按鈕並保住焦點", async () => {
    const { calls } = await openStrict(crowded);
    const button = more();
    button.focus();
    fireEvent.click(button);
    fireEvent.click(button);

    expect(calls.map((call) => call.url)).toEqual(["/api/events/evt-1/correlations?offset=1"]);
    expect(button.textContent).toBe("載入中…");
    expect(button.getAttribute("aria-disabled")).toBe("true");
    await calls[0].respond({ items: [correlation(2)], total: 3, data_version: 1 });

    expect(correlationNames()).toEqual(["cor-1", "cor-2"]);
    expect(progress().textContent).toContain("已載入 2／共 3 筆");
    expect(document.activeElement).toBe(button);
    fireEvent.click(button);
    expect(calls[1].url).toBe("/api/events/evt-1/correlations?offset=2");
    await calls[1].respond({ items: [correlation(3)], total: 3, data_version: 1 });

    expect(correlationNames()).toEqual(["cor-1", "cor-2", "cor-3"]);
    expect(progress().textContent).toContain("已載入 3／共 3 筆");
    expect(button.isConnected).toBe(false);
    expect(document.activeElement).toBe(progress());
  });

  it("焦點已移往他處時，載齊不搶焦點", async () => {
    const { calls } = await openStrict({ ...crowded, correlations_total: 2 });
    fireEvent.click(more());
    const elsewhere = screen.getByRole("combobox", { name: "事件類型" });
    elsewhere.focus();

    await calls[0].respond({ items: [correlation(2)], total: 2, data_version: 1 });

    expect(document.activeElement).toBe(elsewhere);
  });

  it("逐頁接上 ais_gap 佐證", async () => {
    const { calls, panel } = await openStrict(crowdedGap);
    const table = () =>
      within(panel).getByRole("table", { name: "中斷期間採認為佐證的 RF 偵測" });
    fireEvent.click(screen.getByRole("button", { name: "載入更多佐證" }));
    expect(calls[0].url).toBe("/api/events/evt-1/evidence?offset=1");

    await calls[0].respond({ items: [gapItem(2), gapItem(3)], total: 3, data_version: 1 });

    expect(within(table()).getAllByRole("row")).toHaveLength(4);
    expect(within(table()).getByText("det-3")).toBeDefined();
    expect(within(panel).getByText("佐證：已載入 3／共 3 筆。")).toBeDefined();
    expect(screen.queryByRole("button", { name: "載入更多佐證" })).toBeNull();
  });

  it("載入失敗顯示原因，重試沿用同一位移量", async () => {
    const { calls } = await openStrict(crowded);
    const button = more();
    button.focus();
    fireEvent.click(button);

    await calls[0].respond({ error: { code: "x", message: "服務忙碌" } }, 503);

    expect(screen.getByRole("alert").textContent).toBe("無法載入更多關聯紀錄：服務忙碌");
    expect(screen.getByRole("button", { name: "重試載入關聯紀錄" })).toBe(button);
    expect(document.activeElement).toBe(button);
    expect(correlationNames()).toEqual(["cor-1"]);
    fireEvent.click(button);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(calls[1].url).toBe(calls[0].url);
    await calls[1].respond({ items: [correlation(2), correlation(3)], total: 3, data_version: 1 });
    expect(correlationNames()).toEqual(["cor-1", "cor-2", "cor-3"]);
  });

  it.each([
    ["版本改變（編號與總數相同）", { items: [correlation(2)], total: 3, data_version: 2 }],
    ["總數改變", { items: [correlation(2)], total: 4, data_version: 1 }],
    ["出現重複紀錄", { items: [correlation(1)], total: 3, data_version: 1 }],
    ["沒有下一頁", { items: [], total: 3, data_version: 1 }],
  ])("%s：不接上另一版資料，改為重新載入明細", async (_name, page) => {
    const { server, calls } = await openStrict(crowded);
    fireEvent.click(more());
    await calls[0].respond(page);

    expect(correlationNames()).toEqual(["cor-1"]);
    expect(screen.getByRole("alert").textContent).toContain("資料在明細載入後已變動");
    const detailCount = server.detailCount;
    fireEvent.click(screen.getByRole("button", { name: "重新載入明細" }));
    await waitFor(() => expect(more()).toBeDefined());
    expect(server.detailCount).toBe(detailCount + 1);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("切換事件時取消請求，遲到的回應不併入另一個事件", async () => {
    const { server, calls } = startOverflowServer(crowded);
    const view = render(<EventsPage initialEventId="evt-1" />, { wrapper: Providers });
    await screen.findByText("人工處置");
    fireEvent.click(more());
    server.detail = { ...crowded, event_id: "evt-2" };

    view.rerender(<EventsPage initialEventId="evt-2" />);
    await screen.findByText("evt-2", { selector: "dd" });
    expect(calls[0].signal.aborted).toBe(true);
    await calls[0].respond({ items: [correlation(2)], total: 3, data_version: 1 });

    expect(correlationNames()).toEqual(["cor-1"]);
    fireEvent.click(more());
    expect(calls[1].url).toBe("/api/events/evt-2/correlations?offset=1");
  });

  it("明細重新載入時取消請求並清掉已接上的紀錄", async () => {
    const { server, calls } = await openStrict(crowded);
    fireEvent.click(more());
    await calls[0].respond({ items: [correlation(2)], total: 3, data_version: 1 });
    fireEvent.click(more());
    expect(correlationNames()).toEqual(["cor-1", "cor-2"]);
    const detailCount = server.detailCount;

    // 處置成功後明細會重新載入
    fillForm("已確認", "");
    fireEvent.click(submitButton());

    await waitFor(() => expect(correlationNames()).toEqual(["cor-1"]));
    expect(server.detailCount).toBeGreaterThan(detailCount);
    expect(calls[1].signal.aborted).toBe(true);
    await calls[1].respond({ items: [correlation(3)], total: 3, data_version: 1 });
    expect(correlationNames()).toEqual(["cor-1"]);
    expect(progress().textContent).toContain("已載入 1／共 3 筆");
    fireEvent.click(more());
    expect(calls[2].url).toBe("/api/events/evt-1/correlations?offset=1");
  });

  it("未附上的快照可個別載入，失敗可重試，載入後焦點不遺失", async () => {
    const { calls } = await openStrict({
      ...darkTarget,
      status: "confirmed",
      dispositions: [omitted],
    });
    const button = screen.getByRole("button", { name: /^載入快照/ });
    button.focus();
    fireEvent.click(button);
    fireEvent.click(button);
    expect(calls.map((call) => call.url)).toEqual(["/api/events/evt-1/dispositions/dsp-1"]);
    expect(button.textContent).toBe("載入中…");

    await calls[0].respond({ error: { code: "x", message: "服務忙碌" } }, 503);
    expect(screen.getByRole("alert").textContent).toBe("無法載入證據快照：服務忙碌");
    expect(screen.getByRole("button", { name: /^重試載入快照/ })).toBe(button);
    fireEvent.click(button);
    await calls[1].respond({
      ...omitted,
      evidence_json: '{"version":1}',
      evidence_json_omitted: false,
    });

    const snapshot = screen.getByText("處置當下的證據快照").closest("details");
    expect(snapshot?.open).toBe(true);
    expect(snapshot?.querySelector("pre")?.textContent).toBe('{\n  "version": 1\n}');
    expect(button.isConnected).toBe(false);
    expect(document.activeElement).toBe(screen.getByRole("group", { name: /^較舊處置的快照/ }));
  });

  it("佐證分頁的版本不同時同樣不接上", async () => {
    const { calls, panel } = await openStrict(crowdedGap);
    fireEvent.click(screen.getByRole("button", { name: "載入更多佐證" }));
    await calls[0].respond({ items: [gapItem(2), gapItem(3)], total: 3, data_version: 2 });

    expect(within(panel).getByText("佐證：已載入 1／共 3 筆。")).toBeDefined();
    expect(within(panel).queryByText("det-2")).toBeNull();
    expect(screen.getByRole("button", { name: "重新載入明細" })).toBeDefined();
  });

  /** 扣住下一次明細回應；回傳放行函式 */
  function holdDetail(server: ReturnType<typeof startOverflowServer>["server"]) {
    let release: () => void = () => undefined;
    server.gate = new Promise<void>((resolve) => (release = resolve));
    return () => act(async () => release());
  }

  /** 處置衝突會重新載入明細，但內容不變 */
  function reloadByConflict(server: Server) {
    server.respond = async () =>
      json({ error: { code: "event_status_conflict", message: "conflict" } }, 409);
    fillForm("誤報", "");
    fireEvent.click(submitButton());
  }

  const reasonOf = (button: HTMLElement) =>
    document.getElementById(button.getAttribute("aria-describedby") ?? "")?.textContent;

  it("明細重新載入中與失敗時暫停載入並說明原因，重試成功後恢復", async () => {
    const { server, calls } = await openStrict(crowded);
    const button = more();
    fireEvent.click(button);
    const release = holdDetail(server);
    reloadByConflict(server);
    await screen.findByText("事件明細載入中…");

    expect(calls[0].signal.aborted).toBe(true);
    await waitFor(() => expect(button.textContent).toBe("載入更多關聯紀錄"));
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(reasonOf(button)).toBe("明細重新載入中，完成前暫停載入。");
    fireEvent.click(button);
    expect(calls).toHaveLength(1);

    server.failDetail = true;
    await release();
    await screen.findByText(/無法載入事件明細/);
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(reasonOf(button)).toBe("明細重新載入失敗，請先重試載入明細。");
    fireEvent.click(button);
    expect(calls).toHaveLength(1);

    server.failDetail = false;
    fireEvent.click(screen.getByRole("button", { name: "重試" }));
    await waitFor(() => expect(button.getAttribute("aria-disabled")).toBe("false"));
    expect(button.getAttribute("aria-describedby")).toBeNull();
    fireEvent.click(button);
    expect(calls).toHaveLength(2);
  });

  it("明細重新載入一完成就點擊，新請求不被舊版的清除取消", async () => {
    const { server, calls } = startOverflowServer(crowded);
    render(<EventsPage initialEventId="evt-1" />, { wrapper: Providers });
    await screen.findByText("人工處置");
    const button = more();
    let release: () => void = () => undefined;
    server.gate = new Promise<void>((resolve) => (release = resolve));
    reloadByConflict(server);
    await screen.findByText("事件明細載入中…");
    expect(button.getAttribute("aria-disabled")).toBe("true");
    // MutationObserver 的回呼緊接在 commit 之後、passive effect 之前
    const observer = new MutationObserver(() => {
      if (button.getAttribute("aria-disabled") === "false") {
        observer.disconnect();
        button.click();
      }
    });
    observer.observe(button, { attributeFilter: ["aria-disabled"] });

    // 不包在 act 內放行，commit 與 effect 才會照瀏覽器中的順序排程
    release();
    await waitFor(() => expect(calls).toHaveLength(1));
    await flushEffects();

    expect(calls[0].signal.aborted).toBe(false);
    await calls[0].respond({ items: [correlation(2)], total: 3, data_version: 1 });
    expect(correlationNames()).toEqual(["cor-1", "cor-2"]);
  });

  it("「重新載入明細」進行中標示載入，失敗後可再按一次", async () => {
    const { server, calls } = await openStrict(crowded);
    fireEvent.click(more());
    await calls[0].respond({ items: [correlation(2)], total: 3, data_version: 2 });
    const button = screen.getByRole("button", { name: "重新載入明細" });
    const release = holdDetail(server);
    const detailCount = server.detailCount;
    fireEvent.click(button);

    expect(button.textContent).toBe("重新載入中…");
    expect(button.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(button);
    server.failDetail = true;
    await release();
    await screen.findByText(/無法載入事件明細/);
    expect(button.textContent).toBe("重新載入明細");
    expect(button.getAttribute("aria-disabled")).toBe("false");

    server.failDetail = false;
    fireEvent.click(button);
    await waitFor(() => expect(button.textContent).toBe("載入更多關聯紀錄"));
    expect(server.detailCount).toBe(detailCount + 1);
  });

  const summaryOf = (index: number) =>
    within(screen.getByRole("article", { name: new RegExp(`cor-${index}$`) })).getByText(
      new RegExp(`raw-${index}`),
      { selector: "summary" },
    );

  it("重新載入清掉焦點所在的紀錄時，焦點移到進度群組", async () => {
    const { server, calls } = await openStrict(crowded);
    fireEvent.click(more());
    await calls[0].respond({ items: [correlation(2)], total: 3, data_version: 1 });
    const summary = summaryOf(2);
    summary.focus();

    reloadByConflict(server);

    await waitFor(() => expect(summary.isConnected).toBe(false));
    expect(document.activeElement).toBe(progress());
  });

  it("重新載入後不再超量且焦點所在的紀錄消失時，焦點移到明細", async () => {
    const { server, calls, panel } = await openStrict(crowded);
    fireEvent.click(more());
    await calls[0].respond({ items: [correlation(2)], total: 3, data_version: 1 });
    const summary = summaryOf(2);
    summary.focus();
    server.detail = { ...darkTarget };

    reloadByConflict(server);

    await waitFor(() => expect(summary.isConnected).toBe(false));
    expect(document.activeElement).toBe(panel);
  });

  it("沒有超量時不產生可聚焦的空群組", async () => {
    const { panel } = await openStrict(darkTarget);

    expect(within(panel).queryByRole("group", { name: /載入進度/ })).toBeNull();
    expect(panel.querySelector(".event-more")).toBeNull();
  });

  const disposedTwice: EventDetail = {
    ...darkTarget,
    status: "confirmed",
    dispositions: [
      omitted,
      { ...omitted, disposition_id: "dsp-2", disposed_at: "2026-01-01T02:00:00Z" },
    ],
  };
  const full = (record: DispositionRecord) => ({
    ...record,
    evidence_json: '{"version":1}',
    evidence_json_omitted: false,
  });
  const earlier = "2026-01-01 01:00:00 UTC 的處置";
  const later = "2026-01-01 02:00:00 UTC 的處置";
  const snapshotGroup = (when: string) =>
    screen.getByRole("group", { name: `較舊處置的快照（${when}）` });
  const snapshotButton = (when: string) =>
    screen.getByRole("button", { name: `載入快照（${when}）` });

  it("多筆省略快照以處置時間區分，狀態列在載入前後為同一個", async () => {
    const { calls } = await openStrict(disposedTwice);
    const status = within(snapshotGroup(later)).getByRole("status");
    expect(status.textContent).toBe("");

    fireEvent.click(snapshotButton(later));
    expect(calls[0].url).toBe("/api/events/evt-1/dispositions/dsp-2");
    expect(status.textContent).toBe("證據快照載入中…");
    await calls[0].respond(full(disposedTwice.dispositions[1]));

    expect(within(snapshotGroup(later)).getByRole("status")).toBe(status);
    expect(status.textContent).toBe("已載入證據快照。");
    expect(within(snapshotGroup(earlier)).queryByText("處置當下的證據快照")).toBeNull();
    expect(snapshotButton(earlier)).toBeDefined();
  });

  it("焦點所在的快照在重新載入後改為省略時，焦點移到明細", async () => {
    const { server, panel } = await openStrict({
      ...disposedTwice,
      dispositions: [full(omitted)],
    });
    const summary = screen.getByText("處置當下的證據快照");
    summary.focus();
    server.detail = { ...server.detail, dispositions: [omitted] };

    reloadByConflict(server);

    await waitFor(() => expect(summary.isConnected).toBe(false));
    expect(document.activeElement).toBe(panel);
  });

  it("切換事件時取消快照請求，遲到的回應不顯示", async () => {
    const { server, calls } = startOverflowServer(disposedTwice);
    const view = render(<EventsPage initialEventId="evt-1" />, { wrapper: Providers });
    await screen.findByText("人工處置");
    fireEvent.click(snapshotButton(earlier));
    server.detail = { ...disposedTwice, event_id: "evt-2" };

    view.rerender(<EventsPage initialEventId="evt-2" />);
    await screen.findByText("evt-2", { selector: "dd" });
    expect(calls[0].signal.aborted).toBe(true);
    await calls[0].respond(full(omitted));

    expect(screen.queryByText("處置當下的證據快照")).toBeNull();
    expect(snapshotButton(earlier).textContent).toBe("載入快照");
  });

  it("明細重新載入後清掉快照、取消請求，焦點移到該筆群組", async () => {
    const { server, calls } = await openStrict(disposedTwice);
    fireEvent.click(snapshotButton(earlier));
    await calls[0].respond(full(omitted));
    fireEvent.click(snapshotButton(later));
    const summary = screen.getByText("處置當下的證據快照");
    summary.focus();

    reloadByConflict(server);

    await waitFor(() => expect(summary.isConnected).toBe(false));
    expect(document.activeElement).toBe(snapshotGroup(earlier));
    expect(within(snapshotGroup(earlier)).getByRole("status").textContent).toBe("");
    expect(snapshotButton(earlier)).toBeDefined();
    expect(calls[1].signal.aborted).toBe(true);
    await calls[1].respond(full(disposedTwice.dispositions[1]));
    expect(screen.queryByText("處置當下的證據快照")).toBeNull();
    expect(snapshotButton(later).textContent).toBe("載入快照");
  });
});

describe("重新載入失敗", () => {
  const busy = () => json({ error: { code: "x", message: "服務忙碌" } }, 503);
  const STALE = "以下為上次成功載入的資料。";

  it("清單仍留有舊資料時註明；按鈕不停用，焦點不遺失", async () => {
    let broken = false;
    vi.stubGlobal("fetch", async () =>
      broken ? busy() : json({ items: [summary], total: 1 }),
    );
    render(<EventsPage />, { wrapper: Providers });
    await screen.findByText("共 1 筆");
    expect(screen.queryByText(STALE)).toBeNull();
    broken = true;
    const reload = screen.getByRole("button", { name: "重新載入" });
    reload.focus();

    fireEvent.click(reload);

    expect((await screen.findByRole("alert")).textContent).toContain(STALE);
    expect(screen.getByRole("table")).toBeDefined();
    expect(document.activeElement).toBe(reload);
    expect(reload.matches(":disabled")).toBe(false);
  });

  it("首次載入就失敗時不宣稱有舊資料", async () => {
    vi.stubGlobal("fetch", async () => busy());
    render(<EventsPage />, { wrapper: Providers });

    expect((await screen.findByRole("alert")).textContent).not.toContain("上次成功載入");
  });

  it("明細的狀態列在載入開始前就存在，重載失敗時註明舊資料", async () => {
    const server = startServer();
    const base = globalThis.fetch;
    let gate: Promise<void> | null = null;
    let release: () => void = () => undefined;
    let broken = false;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      if (url !== "/api/events/evt-1") {
        return base(url, init);
      }
      await gate;
      return broken ? busy() : base(url, init);
    });
    const panel = await openDetail();
    const status = panel.querySelector(':scope > p[role="status"]');
    expect(status?.textContent).toBe("");

    gate = new Promise<void>((resolve) => (release = resolve));
    server.respond = async () =>
      json({ error: { code: "event_status_conflict", message: "conflict" } }, 409);
    fillForm("誤報", "");
    fireEvent.click(submitButton());

    expect(await screen.findByText("事件明細載入中…")).toBe(status);
    expect(screen.queryByText(STALE)).toBeNull();
    broken = true;
    await act(async () => release());
    await screen.findByText(/無法載入事件明細/);
    expect(within(panel).getByText(STALE)).toBeDefined();
    expect(within(panel).getByText("人工處置")).toBeDefined();
  });

  it("明細首次載入就失敗時不宣稱有舊資料", async () => {
    vi.stubGlobal("fetch", async (url: string) =>
      url.startsWith("/api/events/") ? busy() : json({ items: [], total: 0 }),
    );
    render(<EventsPage initialEventId="evt-1" />, { wrapper: Providers });

    await screen.findByText(/無法載入事件明細/);
    expect(screen.queryByText(STALE)).toBeNull();
  });
});

describe("分頁", () => {
  const rows = (first: number, count: number): EventSummary[] =>
    Array.from({ length: count }, (_, index) => ({ ...summary, event_id: `evt-${first + index}` }));

  /** 依 offset 回應對應頁面；total 可在測試中途調整 */
  function startPagedServer() {
    const server = {
      total: 450,
      listUrls: [] as string[],
      /** 設定後清單請求要等它完成才回應 */
      gate: null as Promise<void> | null,
      broken: false,
    };
    let status: EventSummary["status"] = "pending";
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      if (init.method === "POST") {
        status = (JSON.parse(String(init.body)) as DispositionRequest).status;
        return json({}, 201);
      }
      if (url.startsWith("/api/events/")) {
        return json({ ...darkTarget, status, event_id: url.slice("/api/events/".length) });
      }
      server.listUrls.push(url);
      await server.gate;
      if (server.broken) {
        return json({ error: { code: "x", message: "服務忙碌" } }, 503);
      }
      const offset = Number(new URL(url, "http://localhost").searchParams.get("offset"));
      const count = Math.max(0, Math.min(200, server.total - offset));
      return json({ items: rows(offset + 1, count), total: server.total });
    });
    return server;
  }

  const next = () => screen.getByRole("button", { name: "下一頁" });
  const row = (index: number) =>
    screen.findByRole("button", { name: new RegExp(`evt-${index}$`) });
  const lastUrl = (server: ReturnType<typeof startPagedServer>) => server.listUrls.at(-1);

  async function openSecondPage() {
    const server = startPagedServer();
    render(<EventsPage />, { wrapper: Providers });
    await screen.findByText("第 1–200 筆，共 450 筆");
    fireEvent.click(next());
    await screen.findByText("第 201–400 筆，共 450 筆");
    return server;
  }

  it("下一頁帶位移查詢；載入中焦點留在按鈕上，連點不重送", async () => {
    const server = startPagedServer();
    render(<EventsPage />, { wrapper: Providers });
    await screen.findByText("第 1–200 筆，共 450 筆");
    let release: () => void = () => undefined;
    server.gate = new Promise<void>((resolve) => (release = resolve));
    const button = next();
    button.focus();

    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.click(button);

    expect(server.listUrls).toEqual([
      "/api/events?limit=200&offset=0",
      "/api/events?limit=200&offset=200",
    ]);
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(document.activeElement).toBe(button);
    await act(async () => release());
    expect(await screen.findByText("第 201–400 筆，共 450 筆")).toBeDefined();
    expect(document.activeElement).toBe(button);
  });

  const choose = (name: string, value: string) =>
    fireEvent.change(screen.getByRole("combobox", { name }), { target: { value } });

  it.each([
    ["事件類型", () => choose("事件類型", "ais_gap")],
    ["事件狀態", () => choose("事件狀態", "pending")],
    [
      "顯示已失效事件",
      () => fireEvent.click(screen.getByRole("checkbox", { name: "顯示已失效事件" })),
    ],
  ])("第 2 頁變更「%s」時回到第一頁", async (_name, change) => {
    const server = await openSecondPage();
    const count = server.listUrls.length;

    change();

    await screen.findByText("第 1–200 筆，共 450 筆");
    expect(server.listUrls).toHaveLength(count + 1);
    expect(lastUrl(server)).toContain("limit=200&offset=0");
  });

  it("總數變少時移到最後一個有效頁", async () => {
    const server = await openSecondPage();
    fireEvent.click(next());
    await screen.findByText("第 401–450 筆，共 450 筆");
    server.total = 250;

    fireEvent.click(screen.getByRole("button", { name: "重新載入" }));

    expect(await screen.findByText("第 201–250 筆，共 250 筆")).toBeDefined();
    expect(lastUrl(server)).toBe("/api/events?limit=200&offset=200");
  });

  it("第 2 頁處置後重新載入第 2 頁", async () => {
    const server = await openSecondPage();
    fireEvent.click(await row(201));
    const panel = await screen.findByRole("region", { name: "事件明細" });
    await within(panel).findByText("人工處置");
    const count = server.listUrls.length;

    fillForm("已確認", "");
    fireEvent.click(submitButton());

    await waitFor(() => expect(server.listUrls).toHaveLength(count + 1));
    expect(lastUrl(server)).toBe("/api/events?limit=200&offset=200");
    expect(await screen.findByText("第 201–400 筆，共 450 筆")).toBeDefined();
  });

  it("第 2 頁時改到狀態連結，從第一頁查詢", async () => {
    const server = startPagedServer();
    window.location.hash = "#/events";
    render(<App />, { wrapper: StrictMode });
    await screen.findByText("第 1–200 筆，共 450 筆");
    fireEvent.click(next());
    await screen.findByText("第 201–400 筆，共 450 筆");

    window.location.hash = "#/events?status=pending";

    await waitFor(() =>
      expect(lastUrl(server)).toBe("/api/events?status=pending&limit=200&offset=0"),
    );
    expect(await screen.findByText("第 1–200 筆，共 450 筆")).toBeDefined();
    expect(lastUrl(server)).toBe("/api/events?status=pending&limit=200&offset=0");
  });

  it.each([
    ["上一頁", "第 1–200 筆，共 450 筆"],
    ["重新載入", "第 201–400 筆，共 450 筆"],
  ])("第 2 頁首次載入失敗：不宣稱有舊資料，可用「%s」恢復", async (name, range) => {
    const server = startPagedServer();
    render(<EventsPage />, { wrapper: Providers });
    await screen.findByText("第 1–200 筆，共 450 筆");
    server.broken = true;

    fireEvent.click(next());

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("服務忙碌");
    expect(alert.textContent).not.toContain("上次成功載入");
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByRole("group", { name: "事件清單分頁" }).textContent).toContain("第 2 頁");

    server.broken = false;
    fireEvent.click(screen.getByRole("button", { name }));

    expect(await screen.findByText(range)).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("第 2 頁重新載入失敗時保留資料列並註明", async () => {
    const server = await openSecondPage();
    server.broken = true;

    fireEvent.click(screen.getByRole("button", { name: "重新載入" }));

    expect((await screen.findByRole("alert")).textContent).toContain("以下為上次成功載入的資料。");
    expect(await row(201)).toBeDefined();
    expect(screen.getByRole("group", { name: "事件清單分頁" }).textContent).toContain("第 2 頁");
  });

  it("換頁後明細保持開啟，該列不在本頁時關閉後焦點移到清單", async () => {
    startPagedServer();
    render(<EventsPage />, { wrapper: Providers });
    fireEvent.click(await row(1));
    const panel = await screen.findByRole("region", { name: "事件明細" });

    fireEvent.click(next());
    await screen.findByText("第 201–400 筆，共 450 筆");
    expect(screen.getByRole("region", { name: "事件明細" })).toBe(panel);
    fireEvent.click(within(panel).getByRole("button", { name: "關閉明細" }));

    expect(document.activeElement).toBe(screen.getByRole("region", { name: "事件列表" }));
  });
});

describe("網址指定狀態", () => {
  const eventId = "evt-000000000000000a";

  function startRouteServer() {
    const urls: string[] = [];
    vi.stubGlobal("fetch", async (url: string) => {
      if (url === "/api/ais-sources/status") {
        return json({ mode: "synthetic" });
      }
      urls.push(url);
      if (url.startsWith("/api/events/")) {
        return json({ ...darkTarget, event_id: url.slice("/api/events/".length) });
      }
      return json({ items: [summary], total: 1 });
    });
    return urls;
  }

  function renderAt(hash: string) {
    window.location.hash = hash;
    render(<App />, { wrapper: StrictMode });
  }

  const select = (name: string) => screen.getByRole<HTMLSelectElement>("combobox", { name });
  const superseded = () =>
    screen.getByRole<HTMLInputElement>("checkbox", { name: "顯示已失效事件" });

  it("待確認連結只帶狀態條件查詢", async () => {
    const urls = startRouteServer();
    renderAt("#/events?status=pending");
    await screen.findByText("共 1 筆");

    expect(select("事件狀態").value).toBe("pending");
    expect(new Set(urls)).toEqual(new Set(["/api/events?status=pending&limit=200&offset=0"]));
  });

  it("停留在事件頁時改到狀態連結，清掉其他篩選", async () => {
    const urls = startRouteServer();
    renderAt("#/events");
    await screen.findByText("共 1 筆");
    fireEvent.change(select("事件類型"), { target: { value: "ais_gap" } });
    fireEvent.click(superseded());

    window.location.hash = "#/events?status=pending";

    await waitFor(() => expect(select("事件狀態").value).toBe("pending"));
    expect(select("事件類型").value).toBe("");
    expect(superseded().checked).toBe(false);
    await waitFor(() => expect(urls.at(-1)).toBe("/api/events?status=pending&limit=200&offset=0"));
  });

  it("在狀態連結上改類型後開啟事件連結，狀態與類型都保留", async () => {
    const urls = startRouteServer();
    renderAt("#/events?status=pending");
    await screen.findByText("共 1 筆");
    fireEvent.change(select("事件類型"), { target: { value: "ais_gap" } });

    window.location.hash = `#/events/${eventId}`;

    await screen.findByRole("region", { name: "事件明細" });
    expect(select("事件狀態").value).toBe("pending");
    expect(select("事件類型").value).toBe("ais_gap");
    expect(urls.filter((url) => url.startsWith("/api/events?")).at(-1)).toBe(
      "/api/events?type=ais_gap&status=pending&limit=200&offset=0",
    );
  });

  it("手動改篩選不改寫網址，之後開啟事件連結仍保留篩選", async () => {
    startRouteServer();
    renderAt("#/events?status=bogus");
    await screen.findByText("共 1 筆");
    expect(select("事件狀態").value).toBe("");
    fireEvent.change(select("事件狀態"), { target: { value: "monitoring" } });
    fireEvent.click(superseded());
    expect(window.location.hash).toBe("#/events?status=bogus");

    window.location.hash = `#/events/${eventId}`;

    await screen.findByRole("region", { name: "事件明細" });
    expect(select("事件狀態").value).toBe("monitoring");
    expect(superseded().checked).toBe(true);
  });

  it.each([
    "evt-000000000000000",
    "evt-0000000000000000a",
    "evt-000000000000000A",
  ])("格式不符的事件連結（%s）不送出明細請求", async (bad) => {
    const urls = startRouteServer();
    renderAt(`#/events/${bad}`);
    await screen.findByText("共 1 筆");

    expect(screen.queryByRole("region", { name: "事件明細" })).toBeNull();
    expect(urls.filter((url) => url.startsWith("/api/events/"))).toEqual([]);
  });

  it("16 位十六進位的事件連結開啟明細", async () => {
    const urls = startRouteServer();
    renderAt(`#/events/${eventId}`);
    await screen.findByRole("region", { name: "事件明細" });

    expect(urls).toContain(`/api/events/${eventId}`);
  });
});
