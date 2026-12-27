import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type {
  CorrelationEvidence,
  DispositionRequest,
  EventDetail,
  EventSummary,
  RecordTrace,
} from "../api/types";
import { RoleProvider, useRole } from "../role";
import { EventsPage } from "./EventsPage";

const summary: EventSummary = {
  event_id: "evt-1",
  batch_id: "batch-1",
  event_type: "dark_target",
  status: "pending",
  mmsi: null,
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

async function openDetail() {
  render(
    <RoleProvider>
      <RoleSwitch />
      <EventsPage />
    </RoleProvider>,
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
    await waitFor(() => expect(server.listUrls.length).toBeGreaterThan(listCount));
    const list = screen.getAllByRole("table")[0];
    await waitFor(() => expect(within(list).getByText("已確認")).toBeDefined());
  });

  it("變更篩選條件會帶參數重新查詢", async () => {
    const server = startServer();
    render(<EventsPage />);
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
    const view = render(<EventsPage />);
    expect(await screen.findByText(/請先匯入資料/)).toBeDefined();
    view.unmount();

    vi.stubGlobal("fetch", async () => json({ items: [summary], total: 7 }));
    render(<EventsPage />);
    expect(await screen.findByText("顯示 1 筆，共 7 筆")).toBeDefined();
  });

  it("清單載入失敗時顯示錯誤", async () => {
    vi.stubGlobal("fetch", async () => json({ error: { code: "x", message: "服務忙碌" } }, 500));
    render(<EventsPage />);
    expect((await screen.findByRole("alert")).textContent).toContain("服務忙碌");
  });

  it("狀態衝突時重新載入明細並保留備註", async () => {
    const server = startServer();
    server.respond = async () => {
      server.detail = { ...server.detail, status: "monitoring" };
      return json({ error: { code: "event_status_conflict", message: "conflict" } }, 409);
    };
    const panel = await openDetail();
    const detailCount = server.detailCount;

    fillForm("誤報", "保留這段");
    fireEvent.click(submitButton());

    expect(await within(panel).findByText(/已被他人變更/)).toBeDefined();
    await waitFor(() => expect(screen.queryByRole("radio", { name: "持續觀察" })).toBeNull());
    expect(server.detailCount).toBeGreaterThan(detailCount);
    expect(noteValue()).toBe("保留這段");
    expect(submitButton().disabled).toBe(true);
  });

  it("其他錯誤顯示訊息並保留輸入", async () => {
    const server = startServer();
    server.respond = async () => json({ error: { code: "x", message: "寫入失敗" } }, 500);
    const panel = await openDetail();

    fillForm("誤報", "稍後再試");
    fireEvent.click(submitButton());

    expect(await within(panel).findByText(/寫入失敗/)).toBeDefined();
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "誤報" }).checked).toBe(true);
    expect(noteValue()).toBe("稍後再試");
  });

  it.each([
    ["network_error", () => Promise.reject(new TypeError("offline"))],
    ["invalid_response", () => Promise.resolve(new Response("<html>", { status: 502 }))],
  ])("%s：結果不明，重新載入明細並保留輸入", async (_code, respond) => {
    const server = startServer();
    server.respond = respond;
    const panel = await openDetail();
    const detailCount = server.detailCount;

    fillForm("誤報", "保留這段");
    fireEvent.click(submitButton());

    expect(await within(panel).findByText(/無法確認處置是否已寫入/)).toBeDefined();
    await waitFor(() => expect(server.detailCount).toBeGreaterThan(detailCount));
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "誤報" }).checked).toBe(true);
    expect(noteValue()).toBe("保留這段");
  });

  it("事件已失效的衝突會重新載入明細並收起表單", async () => {
    const server = startServer();
    server.respond = async () => {
      server.detail = { ...server.detail, is_current: false };
      return json({ error: { code: "event_not_current", message: "事件已失效" } }, 409);
    };
    const panel = await openDetail();

    fillForm("誤報", "");
    fireEvent.click(submitButton());

    expect(await within(panel).findByText(/僅供查閱/)).toBeDefined();
    expect(within(panel).getByText(/處置送出失敗：事件已失效/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "送出處置" })).toBeNull();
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
    render(<EventsPage initialEventId="evt-1" />, { wrapper: RoleProvider });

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
    const view = render(<EventsPage />, { wrapper: RoleProvider });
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

describe("事件明細", () => {
  it("dark_target：無 AIS 候選、分類機率、原文以文字呈現", async () => {
    startServer();
    const panel = await openDetail();
    expect(within(panel).getByText(/沒有可配對的 AIS 候選/)).toBeDefined();
    expect(within(panel).getByRole("table", { name: "分類機率" })).toBeDefined();
    expect(within(panel).getByText("rule-baseline 1.0")).toBeDefined();
    expect(within(panel).getByText("<b>原文</b>")).toBeDefined();
    expect(within(panel).getByText("沒有相關的 AIS 軌跡片段。")).toBeDefined();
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
