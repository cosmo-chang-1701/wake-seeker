import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import type {
  CorrelationEvidence,
  DispositionRecord,
  DispositionRequest,
  EventDetail,
  EventSummary,
  RecordTrace,
} from "../api/types";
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
    expect(submitButton().disabled).toBe(true);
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
    expect(server.listUrls).toEqual(["/api/events"]);

    fireEvent.change(screen.getByRole("combobox", { name: "事件類型" }), {
      target: { value: "ais_gap" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: "事件狀態" }), {
      target: { value: "monitoring" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: "顯示已失效事件" }));

    await waitFor(() =>
      expect(server.listUrls.at(-1)).toBe(
        "/api/events?type=ais_gap&status=monitoring&include_superseded=true",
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
    expect(submitButton().disabled).toBe(true);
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
          new Response('{"error":{"code":"upstream_timeout","message":"後端處理逾時。"}}', {
            status: 504,
          }),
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

  it("切換事件不沿用上一筆的明細與備註", async () => {
    const other = { ...summary, event_id: "evt-2" };
    vi.stubGlobal("fetch", async (url: string) => {
      if (url === "/api/events") {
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
    expect(submitButton().disabled).toBe(true);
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
    expect(
      within(audit).getByText(/目前無法在工作台檢視；快照仍保存於稽核紀錄，並未刪除/),
    ).toBeDefined();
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
  it("關聯紀錄與佐證超量時顯示回傳筆數與總數", async () => {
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

    expect(
      within(panel).getByText("採認為佐證的 RF 偵測共 250 筆，上表僅列出前 1 筆。"),
    ).toBeDefined();
    expect(within(panel).getByText(/關聯紀錄共 251 筆，僅回傳前 1 筆/)).toBeDefined();
  });

  it("dark_target：無 AIS 候選、分類機率、原文以文字呈現", async () => {
    startServer();
    const panel = await openDetail();
    expect(within(panel).getByText(/沒有可配對的 AIS 候選/)).toBeDefined();
    expect(within(panel).getByRole("table", { name: "分類機率" })).toBeDefined();
    expect(within(panel).getByText("rule-baseline 1.0")).toBeDefined();
    expect(within(panel).getByText("<b>原文</b>")).toBeDefined();
    expect(within(panel).getByText("沒有相關的 AIS 軌跡片段。")).toBeDefined();
    expect(within(panel).queryByText(/僅回傳前|僅列出前/)).toBeNull();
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
