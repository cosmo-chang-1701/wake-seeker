import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { describe, expect, it, vi } from "vitest";

import type {
  BatchItem,
  ItemList,
  PipelineRunResponse,
  QualityReport,
  QuarantineItem,
  RunRecord,
  SourceCounts,
} from "../api/types";
import { PipelinePage } from "./PipelinePage";

const NEW_ID = "batch-new";
const OLD_ID = "batch-old";

function batch(batchId: string): BatchItem {
  return {
    batch_id: batchId,
    source_name: `${batchId}.jsonl`,
    message_count: 120,
    landed_at: "2026-01-01T00:00:00Z",
    stages: (
      ["landing", "normalize", "dedupe_validate", "enrich_correlate", "serve"] as const
    ).map((stage) => ({
      stage,
      state: "success",
      input_count: 120,
      output_count: 118,
      new_count: 0,
      duration_ms: 35,
      finished_at: "2026-01-01T00:00:10Z",
    })),
  };
}

const counts: SourceCounts = {
  received: 40,
  unique: 38,
  duplicate: 2,
  late_arrival: 1,
  missing_value: 1,
  quarantined: 3,
  time_corrected: 4,
  format_normalized: 5,
  valid: 35,
  balanced: true,
};

const report: QualityReport = {
  batch_id: NEW_ID,
  content_sha256: "sha",
  synthetic: true,
  data_mode: "synthetic",
  rf_available: true,
  unavailable_event_types: [],
  stale_count: 0,
  expired_count: 0,
  sources: { ais: counts, rf: counts, heartbeat: counts },
  total: counts,
  correlation: {
    status: "available",
    success_rate: 0.875,
    evaluated: 8,
    matched: 7,
    unmatched: 1,
    levels: { high: 5, medium: 1, low: 1 },
    events: { dark_target: 2, ais_gap: 1, implausible_jump: 0, station_degraded: 0 },
    reason: null,
  },
  reconciliation: {
    status: "mismatched",
    seed: 42,
    items: [
      {
        source: "ais",
        metric: "duplicate",
        expected: 5,
        actual: 2,
        difference: -3,
        matched: false,
        missing_samples: ["hash-missing"],
        unexpected_samples: [],
      },
    ],
    events: [{ injection: "dark_target", injected: 3, detected: 2, difference: -1 }],
    unreadable_files: [],
  },
};

const noGroundTruth: QualityReport = {
  ...report,
  correlation: { status: "not_available", success_rate: null, reason: "尚未執行關聯" },
  reconciliation: {
    status: "no_ground_truth",
    seed: null,
    items: [],
    events: [],
    unreadable_files: ["broken.json"],
  },
};

const quarantined: QuarantineItem = {
  raw_id: "raw-1",
  batch_id: NEW_ID,
  source: "rf",
  received_at: "2026-01-01T00:00:05Z",
  quarantined_at: "2026-01-01T00:00:06Z",
  reasons: [
    { reason: "out_of_range", field: "lat" },
    { reason: "new_code", field: "" },
  ],
  raw_payload: '<img src=x alt="注入">',
};

const failedRun: RunRecord = {
  run_id: "run-1",
  batch_id: NEW_ID,
  source_name: "batch-new.jsonl",
  status: "failed",
  started_at: "2026-01-01T00:01:00Z",
  finished_at: "2026-01-01T00:01:01Z",
  duration_ms: 900,
  stages: [
    {
      stage: "serve",
      status: "failed",
      error: "缺少上游結果",
      input_count: 0,
      output_count: 0,
      new_count: 0,
      duration_ms: 900,
      started_at: "2026-01-01T00:01:00Z",
      finished_at: "2026-01-01T00:01:01Z",
    },
  ],
};

interface Reply {
  status: number;
  body: unknown;
}

const ok = (body: unknown): Reply => ({ status: 200, body });
const failure = (status: number, code: string, message: string): Reply => ({
  status,
  body: { error: { code, message } },
});
const list = <T,>(items: T[], total = items.length): ItemList<T> => ({ items, total });

interface Stubs {
  batches?: (url: string) => Reply | Promise<Reply>;
  report?: () => Reply | Promise<Reply>;
  quarantine?: () => Reply | Promise<Reply>;
  runs?: () => Reply | Promise<Reply>;
  run?: () => Reply | Promise<Reply>;
}

function stubApi(stubs: Stubs = {}) {
  const gets: string[] = [];
  const posts: unknown[] = [];
  vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
    let reply: Reply;
    if (init?.method === "POST") {
      posts.push(JSON.parse(String(init.body)));
      const response: PipelineRunResponse = {
        run_id: "run-2",
        batch_id: NEW_ID,
        stages: [],
        stale_stages: [],
      };
      reply = await (stubs.run?.() ?? ok(response));
    } else {
      gets.push(input);
      if (input.startsWith("/api/batches")) {
        reply = (await stubs.batches?.(input)) ?? ok(list([batch(NEW_ID), batch(OLD_ID)], 30));
      } else if (input.startsWith("/api/quality/report")) {
        reply = (await stubs.report?.()) ?? ok(report);
      } else if (input.startsWith("/api/quarantine")) {
        reply = (await stubs.quarantine?.()) ?? ok(list([quarantined], 120));
      } else {
        reply = (await stubs.runs?.()) ?? ok(list([failedRun], 14));
      }
    }
    return new Response(JSON.stringify(reply.body), { status: reply.status });
  });
  return { gets, posts };
}

const section = (name: string) => screen.getByRole("region", { name });
const rerunButton = (stage: string) =>
  screen.getByRole("button", { name: `重跑此階段：${stage}` });
const fullButton = () => screen.getByRole("button", { name: "執行完整管線" });
const pager = (name: string) => within(screen.getByRole("group", { name }));
const quarantinePager = () => pager("隔離資料分頁");

async function renderLoaded(options?: Parameters<typeof render>[1]) {
  const view = render(<PipelinePage />, options);
  await screen.findByText(/對帳結果/);
  return view;
}

describe("PipelinePage", () => {
  it("預設選取最新批次，換批次時載入該批次的各區塊", async () => {
    const { gets } = stubApi();
    await renderLoaded();

    expect(screen.getByText("第 1–2 筆，共 30 筆")).toBeTruthy();
    expect(gets).toContain(`/api/quality/report?batch_id=${NEW_ID}`);
    expect(screen.queryByRole("button", { name: "重跑此階段：原始落地" })).toBeNull();
    expect(within(section("執行紀錄")).getByText(/缺少上游結果/)).toBeTruthy();
    expect(within(section("執行紀錄")).getByText("顯示最新 1 筆，共 14 筆")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: `檢視批次 ${OLD_ID}` }));
    await waitFor(() => {
      expect(gets).toContain(`/api/quality/report?batch_id=${OLD_ID}`);
      expect(gets).toContain(`/api/quarantine?batch_id=${OLD_ID}&limit=50&offset=0`);
      expect(gets).toContain(`/api/pipeline/runs?batch_id=${OLD_ID}&limit=10`);
    });
  });

  it("換批次時隔離分頁歸零並清除上一次的執行訊息", async () => {
    const { gets } = stubApi();
    await renderLoaded();
    fireEvent.click(fullButton());
    await screen.findByText(/執行完成/);
    await screen.findByText('<img src=x alt="注入">');
    fireEvent.click(quarantinePager().getByRole("button", { name: "下一頁" }));
    await within(section("隔離資料")).findByText("第 2 頁");
    await waitFor(() =>
      expect(gets).toContain(`/api/quarantine?batch_id=${NEW_ID}&limit=50&offset=50`),
    );

    fireEvent.click(screen.getByRole("button", { name: `檢視批次 ${OLD_ID}` }));

    await waitFor(() =>
      expect(gets).toContain(`/api/quarantine?batch_id=${OLD_ID}&limit=50&offset=0`),
    );
    expect(gets).not.toContain(`/api/quarantine?batch_id=${OLD_ID}&limit=50&offset=50`);
    expect(quarantinePager().getByText("第 1 頁")).toBeTruthy();
    expect(screen.queryByText(/執行完成/)).toBeNull();
  });

  it("代理逾時不斷言執行失敗", async () => {
    stubApi({ run: () => failure(504, "upstream_timeout", "後端回應逾時。") });
    await renderLoaded();

    fireEvent.click(fullButton());

    expect(await screen.findByText(/無法確認是否執行完成/)).toBeTruthy();
    expect(screen.queryByText(/執行失敗/)).toBeNull();
  });

  it("批次清單重新載入失敗時標示畫面資料可能過時", async () => {
    let broken = false;
    stubApi({
      batches: () =>
        broken ? failure(500, "internal_error", "伺服器錯誤") : ok(list([batch(NEW_ID)])),
      run: () => {
        broken = true;
        return ok({ run_id: "run-2", batch_id: NEW_ID, stages: [], stale_stages: [] });
      },
    });
    await renderLoaded();
    expect(screen.queryByText(/可能已過時/)).toBeNull();

    fireEvent.click(fullButton());

    expect(await screen.findByText(/前次載入的內容，可能已過時/)).toBeTruthy();
    expect(screen.getByRole("button", { name: `檢視批次 ${NEW_ID}` })).toBeTruthy();
  });

  it("所選批次掉出清單時不自行換批次", async () => {
    let pushedOut = false;
    const { gets } = stubApi({
      batches: () => ok(list([batch(pushedOut ? OLD_ID : NEW_ID)], 30)),
      run: () => {
        pushedOut = true;
        return ok({ run_id: "run-2", batch_id: NEW_ID, stages: [], stale_stages: [] });
      },
    });
    await renderLoaded();

    fireEvent.click(fullButton());

    expect(
      await screen.findByText(new RegExp(`批次 ${NEW_ID} 不在目前載入的批次清單中`)),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: /重跑此階段/ })).toBeNull();
    expect(gets.filter((url) => url.includes(`batch_id=${OLD_ID}`))).toEqual([]);
  });

  it("重跑單一階段後重新載入並列出需重跑的下游階段", async () => {
    const { gets, posts } = stubApi({
      run: () =>
        ok({
          run_id: "run-2",
          batch_id: NEW_ID,
          stages: [],
          stale_stages: ["enrich_correlate", "serve"],
        }),
    });
    await renderLoaded();
    const before = gets.length;

    fireEvent.click(rerunButton("去重與驗證"));

    expect(await screen.findByText(/依序重跑：特徵與關聯、服務與事件/)).toBeTruthy();
    expect(posts).toEqual([{ batch_id: NEW_ID, stage: "dedupe_validate" }]);
    await waitFor(() => expect(gets.length).toBe(before + 4));
  });

  it("執行完整管線時請求不帶 stage", async () => {
    const { posts } = stubApi();
    await renderLoaded();

    fireEvent.click(fullButton());

    expect(await screen.findByText(/執行完成/)).toBeTruthy();
    expect(posts).toEqual([{ batch_id: NEW_ID }]);
  });

  it("連點只送出一次，執行期間停用按鈕", async () => {
    let finish: (reply: Reply) => void = () => undefined;
    const { posts } = stubApi({
      run: () => new Promise<Reply>((resolve) => (finish = resolve)),
    });
    await renderLoaded();

    const button = fullButton();
    fireEvent.click(button);
    fireEvent.click(button);

    expect(posts).toHaveLength(1);
    expect(screen.getByText(/可能需要數十秒/)).toBeTruthy();
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(rerunButton("正規化").getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(rerunButton("正規化"));
    expect(posts).toHaveLength(1);

    finish(ok({ run_id: "run-2", batch_id: NEW_ID, stages: [], stale_stages: [] }));
    await screen.findByText(/執行完成/);
    expect(button.getAttribute("aria-disabled")).toBe("false");
  });

  it("管線忙碌時顯示伺服器訊息，之後可再操作", async () => {
    stubApi({ run: () => failure(409, "pipeline_busy", "另一個管線正在執行") });
    await renderLoaded();

    fireEvent.click(fullButton());

    expect(await screen.findByText(/另一個管線正在執行/)).toBeTruthy();
    expect(fullButton().getAttribute("aria-disabled")).toBe("false");
  });

  it("重跑後報告因前置階段未完成時清除舊數字並顯示引導", async () => {
    let ready = true;
    stubApi({
      report: () =>
        ready ? ok(report) : failure(409, "stage_prerequisite", "請先重跑特徵與關聯"),
      run: () => {
        ready = false;
        return ok({ run_id: "run-2", batch_id: NEW_ID, stages: [], stale_stages: [] });
      },
    });
    await renderLoaded();
    expect(screen.getByText(/87\.5%/)).toBeTruthy();

    fireEvent.click(rerunButton("正規化"));

    const region = () => section("資料品質報告");
    expect(await screen.findByText(/請先重跑特徵與關聯/)).toBeTruthy();
    expect(within(region()).queryByText(/87\.5%/)).toBeNull();
    expect(within(region()).queryByRole("table")).toBeNull();
    expect(within(region()).queryByRole("alert")).toBeNull();
    expect(section("隔離資料")).toBeTruthy();
    expect(await screen.findByText(/缺少上游結果/)).toBeTruthy();
  });

  it("以文字標示不一致的指標與差異", async () => {
    stubApi();
    await renderLoaded();

    const table = screen.getByRole("table", { name: "AIS" });
    const row = within(table).getByRole("row", { name: /^重複/ });
    expect(within(row).getByText("-3")).toBeTruthy();
    expect(within(row).getByText("不一致")).toBeTruthy();
    expect(within(row).getByText(/hash-missing/)).toBeTruthy();
    expect(screen.getByRole("table", { name: "注入與偵測事件" })).toBeTruthy();
  });

  it("品質對照在有感測站異常時列出該類型", async () => {
    stubApi({
      report: () =>
        ok({
          ...report,
          correlation: {
            ...report.correlation,
            events: { dark_target: 2, ais_gap: 0, implausible_jump: 0, station_degraded: 4 },
          },
          reconciliation: {
            ...report.reconciliation,
            events: [{ injection: "station_degraded", injected: 3, detected: 4, difference: 1 }],
          },
        }),
    });
    await renderLoaded();

    const table = screen.getByRole("table", { name: "注入與偵測事件" });
    const row = within(table).getByRole("row", { name: /^感測站異常/ });
    expect([...row.children].map((cell) => cell.textContent)).toEqual([
      "感測站異常",
      "3",
      "4",
      "+1",
    ]);
    expect(screen.getByText(/候選事件：.*感測站異常 4/)).toBeTruthy();
  });

  it("較舊的對帳檔不含感測站異常時，對照表不補列", async () => {
    stubApi();
    await renderLoaded();

    const table = screen.getByRole("table", { name: "注入與偵測事件" });
    expect(within(table).getByRole("row", { name: /^無 AIS 目標/ })).toBeTruthy();
    expect(within(table).queryByRole("row", { name: /^感測站異常/ })).toBeNull();
  });

  it("找不到對帳檔且關聯不可用時仍呈現實際筆數", async () => {
    stubApi({ report: () => ok(noGroundTruth) });
    await renderLoaded();

    expect(screen.getByText(/找不到對帳檔$/)).toBeTruthy();
    expect(screen.getByText(/broken\.json/)).toBeTruthy();
    expect(screen.getByText("關聯成功率：尚無（尚未執行關聯）")).toBeTruthy();
    const table = screen.getByRole("table", { name: "AIS" });
    expect(within(table).getByRole("row", { name: /^接收/ }).textContent).toContain("40");
  });

  it("隔離清單分頁送出正確位移，原文以純文字呈現", async () => {
    const { gets } = stubApi();
    const { container } = await renderLoaded();

    expect(await screen.findByText('<img src=x alt="注入">')).toBeTruthy();
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("超出範圍（欄位 lat）、new_code")).toBeTruthy();

    fireEvent.click(quarantinePager().getByRole("button", { name: "下一頁" }));
    await waitFor(() =>
      expect(gets).toContain(`/api/quarantine?batch_id=${NEW_ID}&limit=50&offset=50`),
    );
    await screen.findByText('<img src=x alt="注入">');

    fireEvent.click(quarantinePager().getByRole("button", { name: "上一頁" }));
    await waitFor(() =>
      expect(
        gets.filter((url) => url.startsWith("/api/quarantine") && url.endsWith("&offset=0")),
      ).toHaveLength(2),
    );
  });

  it("沒有批次時說明如何取得資料", async () => {
    stubApi({ batches: () => ok(list<BatchItem>([])) });
    render(<PipelinePage />);

    expect(await screen.findByText("docker compose up")).toBeTruthy();
    expect(screen.getByText("docker compose logs demo-data")).toBeTruthy();
    expect(screen.getByText(/README/)).toBeTruthy();
  });

  const reloadButton = () => screen.getByRole("button", { name: "重新載入" });
  const unavailable = () => failure(500, "internal_error", "伺服器錯誤");

  it("首次載入失敗後，API 恢復時重新載入即可看到資料", async () => {
    let broken = true;
    stubApi({ batches: () => (broken ? unavailable() : ok(list([batch(NEW_ID)]))) });
    render(<PipelinePage />, { wrapper: StrictMode });
    expect((await screen.findByRole("alert")).textContent).toContain("無法載入批次清單");

    broken = false;
    fireEvent.click(reloadButton());

    expect(await screen.findByRole("button", { name: `檢視批次 ${NEW_ID}` })).toBeTruthy();
    expect(await screen.findByText(/對帳結果/)).toBeTruthy();
    expect(screen.queryByText(/無法載入批次清單/)).toBeNull();
  });

  it("清單為空時重新載入可取得後來落地的批次", async () => {
    let landed = false;
    stubApi({ batches: () => ok(list(landed ? [batch(NEW_ID)] : [])) });
    render(<PipelinePage />, { wrapper: StrictMode });
    await screen.findByText("docker compose up");

    landed = true;
    fireEvent.click(reloadButton());

    expect(await screen.findByRole("button", { name: `檢視批次 ${NEW_ID}` })).toBeTruthy();
  });

  it("重新載入各區塊，保留預設批次與上次執行結果", async () => {
    let newer = false;
    const { gets } = stubApi({
      batches: () => ok(list(newer ? [batch("batch-newest"), batch(NEW_ID)] : [batch(NEW_ID)])),
    });
    await renderLoaded({ wrapper: StrictMode });
    newer = true;
    const before = gets.length;

    fireEvent.click(reloadButton());

    expect(await screen.findByRole("button", { name: "檢視批次 batch-newest" })).toBeTruthy();
    expect(gets.slice(before).sort()).toEqual([
      "/api/batches?limit=20&offset=0",
      `/api/pipeline/runs?batch_id=${NEW_ID}&limit=10`,
      `/api/quality/report?batch_id=${NEW_ID}`,
      `/api/quarantine?batch_id=${NEW_ID}&limit=50&offset=0`,
    ]);

    fireEvent.click(fullButton());
    await screen.findByText(/執行完成/);
    fireEvent.click(reloadButton());
    await screen.findByText(/對帳結果/);
    expect(screen.getByText(/執行完成/)).toBeTruthy();
  });

  it.each([
    ["資料品質報告", "重試品質報告", "report", "/api/quality/report", /對帳結果/, ok(report)],
    ["隔離資料", "重試隔離資料", "quarantine", "/api/quarantine", /超出範圍/, ok(list([quarantined]))],
    [
      "執行紀錄",
      "重試執行紀錄",
      "runs",
      "/api/pipeline/runs",
      /缺少上游結果/,
      ok(list([failedRun])),
    ],
  ] as const)("%s載入失敗時可只重試該區塊", async (name, retryName, stub, path, content, recovered) => {
    let broken = true;
    const { gets } = stubApi({ [stub]: () => (broken ? unavailable() : recovered) });
    render(<PipelinePage />, { wrapper: StrictMode });
    const retry = await screen.findByRole("button", { name: retryName });
    expect(section(name).contains(retry)).toBe(true);
    const before = gets.length;

    broken = false;
    retry.focus();
    fireEvent.click(retry);
    // 按鈕隨即消失，焦點留在所屬區塊
    expect(document.activeElement).toBe(section(name));

    expect(await within(section(name)).findByText(content)).toBeTruthy();
    expect(within(section(name)).queryByRole("alert")).toBeNull();
    expect(document.activeElement).toBe(section(name));
    expect(gets.slice(before)).toEqual([expect.stringContaining(path)]);
  });

  it("前置階段未完成時不提供重試", async () => {
    stubApi({ report: () => failure(409, "stage_prerequisite", "請先重跑特徵與關聯") });
    render(<PipelinePage />, { wrapper: StrictMode });

    expect(await screen.findByText(/請先重跑特徵與關聯/)).toBeTruthy();
    expect(within(section("資料品質報告")).queryByRole("button")).toBeNull();
  });

  it.each([
    ["已有資料", [batch(NEW_ID)]],
    ["清單為空", []],
  ])("%s時重新載入會顯示載入中", async (_name, items) => {
    let gate: Promise<void> | null = null;
    stubApi({
      batches: async () => {
        await gate;
        return ok(list(items));
      },
    });
    render(<PipelinePage />, { wrapper: StrictMode });
    await waitFor(() => expect(screen.queryByText("批次清單載入中…")).toBeNull());
    // live region 須在文字出現前就存在，輔助技術才會宣讀
    const before = screen.getAllByRole("status");

    let respond: () => void = () => undefined;
    gate = new Promise<void>((resolve) => (respond = resolve));
    fireEvent.click(reloadButton());

    expect(before).toContain(screen.getByText("批次清單載入中…"));
    await act(async () => respond());
    expect(screen.queryByText("批次清單載入中…")).toBeNull();
  });

  it("重新載入保留使用者選取的非最新批次", async () => {
    const { gets } = stubApi();
    await renderLoaded({ wrapper: StrictMode });
    fireEvent.click(screen.getByRole("button", { name: `檢視批次 ${OLD_ID}` }));
    await screen.findByText(/對帳結果/);
    const before = gets.length;

    fireEvent.click(reloadButton());
    await screen.findByText(/對帳結果/);

    const requested = gets.slice(before);
    expect(requested).toContain(`/api/quality/report?batch_id=${OLD_ID}`);
    expect(requested.filter((url) => url.includes(NEW_ID))).toEqual([]);
    const row = screen.getByRole("button", { name: `檢視批次 ${OLD_ID}` }).closest("tr");
    expect(row?.getAttribute("aria-current")).toBe("true");
  });
});

describe("PipelinePage 的鍵盤操作與訊息", () => {
  it.each([
    ["完整管線", fullButton],
    ["單一階段", () => rerunButton("正規化")],
  ] as const)("執行%s期間焦點留在按鈕上，重複啟動不送出請求", async (_name, control) => {
    let finish: (reply: Reply) => void = () => undefined;
    const { posts } = stubApi({
      run: () => new Promise<Reply>((resolve) => (finish = resolve)),
    });
    await renderLoaded({ wrapper: StrictMode });
    const button = control();
    button.focus();

    fireEvent.click(button);

    expect(document.activeElement).toBe(button);
    expect(button.matches(":disabled")).toBe(false);
    expect(button.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(button);
    expect(posts).toHaveLength(1);

    await act(async () =>
      finish(ok({ run_id: "run-2", batch_id: NEW_ID, stages: [], stale_stages: [] })),
    );
    await screen.findByText(/執行完成/);
    expect(control()).toBe(button);
    expect(document.activeElement).toBe(button);
    expect(button.getAttribute("aria-disabled")).toBe("false");
  });

  it("隔離分頁換頁期間焦點不遺失，停用中的按鈕不換頁", async () => {
    let gate: Promise<void> | null = null;
    let respond: () => void = () => undefined;
    const { gets } = stubApi({
      quarantine: async () => {
        await gate;
        return ok(list([quarantined], 60));
      },
    });
    await renderLoaded({ wrapper: StrictMode });
    await screen.findByText("共 60 筆");
    const requests = () => gets.filter((url) => url.startsWith("/api/quarantine")).length;
    const previous = quarantinePager().getByRole("button", { name: "上一頁" });
    const next = quarantinePager().getByRole("button", { name: "下一頁" });
    let before = requests();
    previous.focus();
    fireEvent.click(previous);
    expect(previous.getAttribute("aria-disabled")).toBe("true");
    expect(quarantinePager().getByText("第 1 頁")).toBeTruthy();
    expect(requests()).toBe(before);

    gate = new Promise<void>((resolve) => (respond = resolve));
    next.focus();
    fireEvent.click(next);

    expect(document.activeElement).toBe(next);
    expect(next.matches(":disabled")).toBe(false);
    expect(next.getAttribute("aria-disabled")).toBe("true");
    expect(previous.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(next);
    fireEvent.click(previous);
    expect(quarantinePager().getByText("第 2 頁")).toBeTruthy();
    expect(requests()).toBe(before + 1);

    await act(async () => respond());
    await screen.findByText("共 60 筆");
    // 已是末頁：焦點仍在「下一頁」，再次啟動不發請求
    expect(document.activeElement).toBe(next);
    expect(next.getAttribute("aria-disabled")).toBe("true");
    before = requests();
    fireEvent.click(next);
    expect(quarantinePager().getByText("第 2 頁")).toBeTruthy();
    expect(requests()).toBe(before);
  });

  it.each([
    ["資料品質報告", "品質報告載入中…"],
    ["隔離資料", "隔離資料載入中…"],
    ["執行紀錄", "執行紀錄載入中…"],
  ])("%s的狀態列在載入開始前就存在，只改變文字", async (name, text) => {
    let gate: Promise<void> | null = null;
    let respond: () => void = () => undefined;
    const held = async (body: unknown) => {
      await gate;
      return ok(body);
    };
    stubApi({
      report: () => held(report),
      quarantine: () => held(list([quarantined])),
      runs: () => held(list([failedRun])),
    });
    await renderLoaded({ wrapper: StrictMode });
    const status = within(section(name)).getByRole("status");
    await waitFor(() => expect(status.textContent).toBe(""));

    gate = new Promise<void>((resolve) => (respond = resolve));
    fireEvent.click(screen.getByRole("button", { name: "重新載入" }));

    expect(within(section(name)).getByRole("status")).toBe(status);
    expect(status.textContent).toBe(text);
    await act(async () => respond());
    await waitFor(() => expect(status.textContent).toBe(""));
  });

  it("執行失敗、執行紀錄與品質報告的階段代號顯示為中文名稱", async () => {
    stubApi({
      run: () => failure(409, "stage_prerequisite", "批次 batch-new 尚未執行 normalize 階段"),
      report: () =>
        ok({
          ...report,
          correlation: {
            status: "not_available",
            success_rate: null,
            reason: "請依序執行 enrich_correlate 與 serve",
          },
        }),
      runs: () =>
        ok(
          list([
            {
              ...failedRun,
              stages: [{ ...failedRun.stages[0], error: "請先重跑 dedupe_validate" }],
            },
          ]),
        ),
    });
    await renderLoaded();

    fireEvent.click(fullButton());

    expect(await screen.findByText(/尚未執行「正規化」階段/)).toBeTruthy();
    expect(await screen.findByText(/請先重跑「去重與驗證」/)).toBeTruthy();
    expect(await screen.findByText(/請依序執行「特徵與關聯」與「服務與事件」/)).toBeTruthy();
  });

  it.each([
    ["stage_prerequisite", 409],
    ["internal_error", 500],
  ])("品質報告的 %s 訊息以中文名稱指稱階段", async (code, status) => {
    stubApi({ report: () => failure(status, code, "尚未執行 enrich_correlate 階段") });
    render(<PipelinePage />);

    expect(await screen.findByText(/尚未執行「特徵與關聯」階段/)).toBeTruthy();
  });
});

describe("切換批次時的狀態列", () => {
  it("各區塊的狀態列先以空白插入，之後才填入文字", async () => {
    let gate: Promise<void> | null = null;
    let respond: () => void = () => undefined;
    const held = async (body: unknown) => {
      await gate;
      return ok(body);
    };
    stubApi({
      report: () => held(report),
      quarantine: () => held(list([quarantined])),
      runs: () => held(list([failedRun])),
    });
    await renderLoaded();
    gate = new Promise<void>((resolve) => (respond = resolve));
    const records: MutationRecord[] = [];
    const observer = new MutationObserver((items) => records.push(...items));
    observer.observe(document.body, { childList: true, subtree: true });

    fireEvent.click(screen.getByRole("button", { name: `檢視批次 ${OLD_ID}` }));

    const statuses = [
      screen.getByText("品質報告載入中…"),
      screen.getByText("隔離資料載入中…"),
      screen.getByText("執行紀錄載入中…"),
    ];
    records.push(...observer.takeRecords());
    observer.disconnect();
    // 帶著文字一起插入的區塊，不會有「對該區塊新增子節點」的紀錄
    for (const status of statuses) {
      expect(records.some((item) => item.target === status && item.addedNodes.length > 0)).toBe(
        true,
      );
    }
    await act(async () => respond());
  });
});

describe("批次清單分頁", () => {
  const batchId = (index: number) => `batch-${String(index).padStart(2, "0")}`;

  /** 依請求的 limit 與 offset 切出該頁；未帶參數時比照 API 預設 */
  function page(url: string, total: number): Reply {
    const query = new URL(url, "http://localhost").searchParams;
    const limit = Number(query.get("limit") ?? 20);
    const offset = Number(query.get("offset") ?? 0);
    const count = Math.max(0, Math.min(limit, total - offset));
    return ok(
      list(
        Array.from({ length: count }, (_, index) => batch(batchId(offset + index + 1))),
        total,
      ),
    );
  }

  const batchPager = () => pager("批次清單分頁");
  const nextPage = () => batchPager().getByRole("button", { name: "下一頁" });
  const previousPage = () => batchPager().getByRole("button", { name: "上一頁" });
  const view = (id: string) => screen.getByRole("button", { name: `檢視批次 ${id}` });
  const queryView = (id: string) => screen.queryByRole("button", { name: `檢視批次 ${id}` });
  const others = (urls: string[]) => urls.filter((url) => !url.startsWith("/api/batches"));

  it("下一頁取得第 21 筆起的批次，且可選取與重跑", async () => {
    const { gets, posts } = stubApi({ batches: (url) => page(url, 30) });
    await renderLoaded();
    expect(screen.getByText("第 1–20 筆，共 30 筆")).toBeTruthy();

    fireEvent.click(nextPage());

    expect(await screen.findByRole("button", { name: "檢視批次 batch-21" })).toBeTruthy();
    expect(gets).toContain("/api/batches?limit=20&offset=20");
    expect(screen.getByText("第 21–30 筆，共 30 筆")).toBeTruthy();
    expect(queryView("batch-20")).toBeNull();

    fireEvent.click(view("batch-21"));
    fireEvent.click(rerunButton("正規化"));

    await screen.findByText(/執行完成/);
    expect(posts).toEqual([{ batch_id: "batch-21", stage: "normalize" }]);
  });

  it("換頁載入中焦點留在按鈕上，不重複請求，各區塊維持掛載", async () => {
    let gate: Promise<void> | null = null;
    let respond: () => void = () => undefined;
    const { gets } = stubApi({
      batches: async (url) => {
        await gate;
        return page(url, 60);
      },
    });
    await renderLoaded({ wrapper: StrictMode });
    const names = ["資料品質報告", "隔離資料", "執行紀錄"];
    const mounted = names.map(section);
    const stageButton = fullButton();
    const next = nextPage();
    const before = gets.length;
    gate = new Promise<void>((resolve) => (respond = resolve));
    next.focus();

    fireEvent.click(next);
    fireEvent.click(next);
    fireEvent.click(previousPage());

    expect(document.activeElement).toBe(next);
    expect(next.matches(":disabled")).toBe(false);
    expect(next.getAttribute("aria-disabled")).toBe("true");
    expect(previousPage().getAttribute("aria-disabled")).toBe("true");
    expect(names.map(section)).toEqual(mounted);
    expect(fullButton()).toBe(stageButton);
    expect(gets.slice(before)).toEqual(["/api/batches?limit=20&offset=20"]);

    await act(async () => respond());
    await screen.findByRole("button", { name: "檢視批次 batch-21" });
    expect(document.activeElement).toBe(next);
    expect(others(gets.slice(before))).toEqual([]);
  });

  it("換頁後仍維持原本預設的批次", async () => {
    const { gets } = stubApi({ batches: (url) => page(url, 30) });
    await renderLoaded();
    const before = gets.length;

    fireEvent.click(nextPage());
    await screen.findByRole("button", { name: "檢視批次 batch-21" });

    expect(screen.getByText(/批次 batch-01 不在目前載入的批次清單中/)).toBeTruthy();
    expect(others(gets.slice(before))).toEqual([]);

    fireEvent.click(previousPage());
    await screen.findByRole("button", { name: "檢視批次 batch-01" });
    expect(view("batch-01").closest("tr")?.getAttribute("aria-current")).toBe("true");
  });

  it("換頁失敗時顯示警示、各區塊保留，仍可回上一頁", async () => {
    const { gets } = stubApi({
      batches: (url) =>
        url.endsWith("offset=20")
          ? failure(500, "internal_error", "伺服器錯誤")
          : page(url, 60),
    });
    await renderLoaded();
    const stageButton = fullButton();
    const quality = section("資料品質報告");

    fireEvent.click(nextPage());

    expect((await screen.findByRole("alert")).textContent).toContain("無法載入批次清單");
    expect(fullButton()).toBe(stageButton);
    expect(section("資料品質報告")).toBe(quality);
    expect(screen.getByText("第 2 頁載入失敗，以下仍為前次載入的第 1 頁內容，批次清單與各階段狀態可能已過時。")).toBeTruthy();
    expect(screen.getByText("第 1–20 筆，共 60 筆")).toBeTruthy();
    expect(batchPager().getByText("第 2 頁")).toBeTruthy();
    expect(nextPage().getAttribute("aria-disabled")).toBe("false");
    expect(previousPage().getAttribute("aria-disabled")).toBe("false");

    fireEvent.click(previousPage());

    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(gets.filter((url) => url === "/api/batches?limit=20&offset=0")).toHaveLength(2);
    expect(batchPager().getByText("第 1 頁")).toBeTruthy();
    expect(view("batch-01")).toBeTruthy();
  });

  it("回上一頁失敗時分頁列仍可操作", async () => {
    let broken = false;
    stubApi({
      batches: (url) =>
        broken && url.endsWith("offset=0")
          ? failure(500, "internal_error", "伺服器錯誤")
          : page(url, 30),
    });
    await renderLoaded();
    fireEvent.click(nextPage());
    await screen.findByRole("button", { name: "檢視批次 batch-21" });

    broken = true;
    fireEvent.click(previousPage());

    expect(await screen.findByText("第 1 頁載入失敗，以下仍為前次載入的第 2 頁內容，批次清單與各階段狀態可能已過時。")).toBeTruthy();
    expect(screen.getByText("第 21–30 筆，共 30 筆")).toBeTruthy();
    expect(batchPager().getByText("第 1 頁")).toBeTruthy();
    expect(nextPage().getAttribute("aria-disabled")).toBe("false");

    fireEvent.click(nextPage());

    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(batchPager().getByText("第 2 頁")).toBeTruthy();
    expect(view("batch-21")).toBeTruthy();
  });

  it("總數變少時移到最後一個有效頁", async () => {
    let total = 60;
    const { gets } = stubApi({ batches: (url) => page(url, total) });
    await renderLoaded();
    fireEvent.click(nextPage());
    await screen.findByRole("button", { name: "檢視批次 batch-21" });
    fireEvent.click(nextPage());
    await screen.findByRole("button", { name: "檢視批次 batch-41" });

    total = 30;
    const before = gets.length;
    fireEvent.click(screen.getByRole("button", { name: "重新載入" }));

    expect(await screen.findByRole("button", { name: "檢視批次 batch-21" })).toBeTruthy();
    await screen.findByText(/對帳結果/);
    const later = gets.slice(before);
    expect(later.filter((url) => url.startsWith("/api/batches"))).toEqual([
      "/api/batches?limit=20&offset=40",
      "/api/batches?limit=20&offset=20",
    ]);
    expect(batchPager().getByText("第 2 頁")).toBeTruthy();
    expect(screen.getByText("第 21–30 筆，共 30 筆")).toBeTruthy();
    expect(screen.getByText(/批次 batch-01 不在目前載入的批次清單中/)).toBeTruthy();
    expect(others(later).every((url) => url.includes("batch_id=batch-01"))).toBe(true);
  });

  it("兩個分頁列以不同的群組名稱區分", async () => {
    stubApi();
    await renderLoaded();
    await screen.findByText("共 120 筆");

    const batches = screen.getByRole("group", { name: "批次清單分頁" });
    expect(batches).not.toBe(screen.getByRole("group", { name: "隔離資料分頁" }));
  });
});
