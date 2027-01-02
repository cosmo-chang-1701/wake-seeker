import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type {
  AisAuditResponse,
  AisCoverageResponse,
  AisSourcesStatusResponse,
  BatchItem,
  EvaluationReport,
  ModelItem,
  StationList,
} from "../api/types";
import { SystemPage } from "./SystemPage";

const aisStatus: AisSourcesStatusResponse = {
  mode: "synthetic",
  is_synthetic: true,
  region_id: "taiwan_strait",
  region_label: "台灣海峽",
  merge_mode: false,
  rf_available: true,
  available_event_types: ["dark_target", "ais_gap", "implausible_jump", "station_degraded"],
  unavailable_event_types: [],
  unavailable_notice: null,
  sources: [
    {
      source_name: "digitraffic",
      coverage_type: "official_live",
      implemented: true,
      configured: true,
      requires_credentials: false,
      license_name: "CC BY 4.0",
      attribution:
        "Fintraffic / digitraffic.fi, CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/) — normalized",
      limitations: "僅涵蓋波羅的海沿岸。",
    },
  ],
};

const aisCoverage: AisCoverageResponse = {
  step_deg: 10,
  total_cells: 648,
  covered_cells: 1,
  uncovered_cells: 647,
  cells: [
    {
      cell_id: "60N_020E",
      min_lat: 60,
      max_lat: 70,
      min_lon: 20,
      max_lon: 30,
      has_coverage: true,
      best_source_type: "official_live",
      candidate_sources: ["digitraffic"],
    },
    {
      cell_id: "00N_150W",
      min_lat: 0,
      max_lat: 10,
      min_lon: -150,
      max_lon: -140,
      has_coverage: false,
      best_source_type: null,
      candidate_sources: [],
    },
  ],
};

const aisAudit: AisAuditResponse = {
  items: [],
  total: 0,
};

const stations: StationList = {
  total: 1,
  reference_time: "2026-01-01T00:10:00Z",
  items: [
    {
      station_id: "station-1",
      health: "offline",
      reported_status: "online",
      is_stale: true,
      last_heartbeat_at: "2026-01-01T00:00:00Z",
      reported_clock_offset_ms: 1500,
      buffered_records: 7,
      heartbeat_count: 42,
    },
  ],
};

const idleModel: ModelItem = {
  model_name: "rule-baseline",
  model_version: "1.0",
  feature_version: "f1",
  is_active: true,
  inference_count: 0,
  detection_count: 0,
  label_counts: { known_vessel: 0, unknown_target: 0, noise: 0 },
  avg_duration_ms: null,
  max_duration_ms: null,
  first_inferred_at: null,
  last_inferred_at: null,
};

function batch(batchId: string): BatchItem {
  return {
    batch_id: batchId,
    source_name: "sim",
    message_count: 1,
    landed_at: "2026-01-01T00:00:00Z",
    stages: [],
  };
}

function report(batchId: string, extra: Partial<EvaluationReport> = {}): EvaluationReport {
  return {
    synthetic: true,
    batch_id: batchId,
    status: "available",
    seed: 42,
    thresholds: { min_precision: 0.81, min_recall: 0.72, gap_min_iou: 0.55 },
    scores: [
      {
        event_type: "dark_target",
        tp: 3,
        fp: 1,
        fn: 2,
        precision: 0.75,
        recall: 0.6,
        passed: false,
      },
      {
        event_type: "ais_gap",
        tp: 0,
        fp: 0,
        fn: 0,
        precision: null,
        recall: null,
        passed: false,
      },
    ],
    dark_targets_injected: 5,
    dark_targets_found: 3,
    untraceable_events: 0,
    unreadable_files: [],
    ...extra,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
}

function failure(status: number, code: string, message: string): Response {
  return json({ error: { code, message } }, status);
}

interface Handlers {
  stations?: () => Response;
  models?: () => Response;
  batches?: () => Response;
  evaluation?: (batchId: string) => Response;
  aisStatus?: () => Response;
  aisCoverage?: () => Response;
  aisAudit?: () => Response;
  aisMode?: (init?: RequestInit) => Response;
}

function stubApi(handlers: Handlers = {}) {
  const fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
    const url = new URL(input, "http://localhost");
    switch (url.pathname) {
      case "/api/stations":
        return handlers.stations?.() ?? json(stations);
      case "/api/models":
        return handlers.models?.() ?? json({ items: [idleModel], total: 1 });
      case "/api/ais-sources/status":
        return handlers.aisStatus?.() ?? json(aisStatus);
      case "/api/ais-sources/coverage":
        return handlers.aisCoverage?.() ?? json(aisCoverage);
      case "/api/ais-sources/audit":
        return handlers.aisAudit?.() ?? json(aisAudit);
      case "/api/ais-sources/mode":
        return handlers.aisMode?.(init) ?? failure(403, "permission_denied", "無權切換");
      case "/api/batches":
        return handlers.batches?.() ?? json({ items: [batch("batch-2")], total: 1 });
      case "/api/evaluation/report": {
        const id = url.searchParams.get("batch_id") ?? "";
        return handlers.evaluation?.(id) ?? json(report(id));
      }
      default:
        throw new Error(`未預期的請求 ${input}`);
    }
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function evaluationCalls(fetchMock: ReturnType<typeof stubApi>): string[] {
  return fetchMock.mock.calls
    .map(([input]) => input)
    .filter((input) => input.startsWith("/api/evaluation"));
}

function region(name: string) {
  return within(screen.getByRole("region", { name }));
}

describe("SystemPage", () => {
  it("顯示感測站健康、帶符號的時鐘偏移、逾時狀態與基準時間", async () => {
    stubApi();
    render(<SystemPage />);

    const row = await screen.findByRole("row", { name: /station-1/ });
    for (const text of ["離線", "連線", "已逾時", "+1500 ms", "2026-01-01 00:00:00 UTC", "42"]) {
      expect(within(row).getByText(text)).toBeTruthy();
    }
    expect(region("感測站").getByText(/基準時間：2026-01-01 00:10:00 UTC/)).toBeTruthy();
  });

  it("第二個感測站顯示未逾時與負的時鐘偏移", async () => {
    const fresh = {
      ...stations.items[0],
      station_id: "station-2",
      health: "healthy" as const,
      is_stale: false,
      reported_clock_offset_ms: -250,
    };
    stubApi({
      stations: () => json({ ...stations, items: [...stations.items, fresh], total: 2 }),
    });
    render(<SystemPage />);

    const row = await screen.findByRole("row", { name: /station-2/ });
    for (const text of ["正常", "未逾時", "-250 ms"]) {
      expect(within(row).getByText(text)).toBeTruthy();
    }
  });

  it("模型的推論統計依欄位順序顯示", async () => {
    const busy: ModelItem = {
      ...idleModel,
      inference_count: 120,
      detection_count: 60,
      label_counts: { known_vessel: 31, unknown_target: 18, noise: 11 },
      avg_duration_ms: 0.125,
      max_duration_ms: 4.5,
      first_inferred_at: "2026-01-01T00:01:00Z",
      last_inferred_at: "2026-01-01T00:09:00Z",
    };
    stubApi({ models: () => json({ items: [busy], total: 1 }) });
    render(<SystemPage />);

    const row = await screen.findByRole("row", { name: /rule-baseline/ });
    expect([...row.querySelectorAll("th, td")].map((cell) => cell.textContent)).toEqual([
      "rule-baseline",
      "1.0",
      "f1",
      "使用中",
      "120",
      "60",
      "31",
      "18",
      "11",
      "0.125 ms",
      "4.5 ms",
      "2026-01-01 00:09:00 UTC",
    ]);
    const headers = region("分類模型").getAllByRole("columnheader");
    expect(headers.map((cell) => cell.textContent)).toEqual([
      "模型",
      "版本",
      "特徵版本",
      "使用狀態",
      "推論次數",
      "偵測筆數",
      "已知船舶",
      "未知目標",
      "雜訊",
      "平均耗時",
      "最長耗時",
      "最後推論時間",
    ]);
    expect(
      region("分類模型").getByText(/重跑管線會增加推論次數.*相異偵測數.*加總等於偵測筆數/),
    ).toBeTruthy();
  });

  it("評估表在有感測站異常時列出分數，IoU 說明涵蓋兩種事件", async () => {
    const score = { tp: 3, fp: 1, fn: 0, precision: 0.75, recall: 1, passed: false };
    stubApi({
      evaluation: (id) =>
        json(report(id, { scores: [{ ...score, event_type: "station_degraded" }] })),
    });
    render(<SystemPage />);

    const row = await screen.findByRole("row", { name: /感測站異常/ });
    expect([...row.children].map((cell) => cell.textContent)).toEqual([
      "感測站異常",
      "3",
      "1",
      "0",
      "0.750",
      "1.000",
      "未達標",
    ]);
    expect(screen.getByText(/AIS 中斷與感測站異常比對的最小時間重疊比（IoU）0\.55/)).toBeTruthy();
  });

  it("評估報告不含感測站異常時不虛構該列", async () => {
    stubApi();
    render(<SystemPage />);

    await screen.findByRole("row", { name: /無 AIS 目標/ });
    expect(screen.queryByRole("row", { name: /感測站異常/ })).toBeNull();
  });

  it("通過的分數顯示達標", async () => {
    stubApi({
      evaluation: (id) =>
        json(
          report(id, {
            scores: [
              {
                event_type: "implausible_jump",
                tp: 4,
                fp: 0,
                fn: 0,
                precision: 1,
                recall: 1,
                passed: true,
              },
            ],
          }),
        ),
    });
    render(<SystemPage />);

    const row = await screen.findByRole("row", { name: /位置跳變/ });
    expect(within(row).getByText("達標")).toBeTruthy();
    expect(within(row).queryByText("未達標")).toBeNull();
  });

  it("重新載入失敗時保留舊資料並註明", async () => {
    let broken = false;
    const respond = (body: unknown) => () =>
      broken ? failure(500, "internal_error", "伺服器錯誤") : json(body);
    stubApi({ stations: respond(stations) });
    render(<SystemPage />);
    await screen.findByRole("row", { name: /station-1/ });
    await screen.findByRole("row", { name: /無 AIS 目標/ });
    expect(screen.queryByText("以下為上次成功載入的資料")).toBeNull();

    broken = true;
    const reload = screen.getByRole("button", { name: "重新載入" });
    await waitFor(() => {
      expect(reload).toHaveProperty("disabled", false);
      expect(screen.queryByText(/載入中…/)).toBeNull();
    });
    fireEvent.click(reload);

    expect(await region("感測站").findByText("以下為上次成功載入的資料")).toBeTruthy();
    expect(region("感測站").getByRole("row", { name: /station-1/ })).toBeTruthy();
    expect(screen.getAllByText("以下為上次成功載入的資料")).toHaveLength(1);
  });

  it("沒有推論的模型不虛構數值", async () => {
    stubApi();
    render(<SystemPage />);

    const row = await screen.findByRole("row", { name: /rule-baseline/ });
    expect(within(row).getAllByText("無")).toHaveLength(3);
    expect(within(row).getByText("使用中")).toBeTruthy();
    expect(within(row).queryByText(/ms/)).toBeNull();
  });

  it("分數、門檻與達標狀態取自回應，比值為 null 時顯示無法計算", async () => {
    stubApi();
    render(<SystemPage />);

    const row = await screen.findByRole("row", { name: /無 AIS 目標/ });
    for (const text of ["0.750", "0.600", "未達標"]) {
      expect(within(row).getByText(text)).toBeTruthy();
    }
    const empty = screen.getByRole("row", { name: /AIS 中斷/ });
    expect(within(empty).getAllByText("無法計算")).toHaveLength(2);
    const evaluation = region("合成資料評估報告");
    expect(evaluation.getByText(/precision ≥ 0\.81、recall ≥ 0\.72.*0\.55/)).toBeTruthy();
    expect(evaluation.getByText(/亂數種子 42.*5 個，找到 3 個.*0 件/)).toBeTruthy();
  });

  it("顯示限制說明與多種子評估指令", async () => {
    stubApi();
    render(<SystemPage />);

    expect(screen.getByText(/僅以合成資料評估.*單一批次.*不代表真實環境/)).toBeTruthy();
    expect(screen.getByText("docker compose run --rm api python -m eval.run")).toBeTruthy();
    await screen.findByRole("row", { name: /無 AIS 目標/ });
  });

  it("找不到對帳檔時顯示說明而非錯誤", async () => {
    stubApi({
      evaluation: (id) =>
        json(report(id, { status: "no_ground_truth", seed: null, scores: [] })),
    });
    render(<SystemPage />);

    expect(await screen.findByText(/沒有對應的 ground truth 對帳檔/)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("管線未完成時顯示說明並隱藏先前載入的分數", async () => {
    let ready = true;
    stubApi({
      evaluation: (id) =>
        ready ? json(report(id)) : failure(409, "stage_prerequisite", "請重跑管線"),
    });
    render(<SystemPage />);
    await screen.findByRole("row", { name: /無 AIS 目標/ });

    ready = false;
    const reload = screen.getByRole("button", { name: "重新載入" });
    fireEvent.click(reload);

    expect(await screen.findByText("尚無法評估：請重跑管線")).toBeTruthy();
    expect(screen.queryByRole("row", { name: /無 AIS 目標/ })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();

    // 再次重新載入的等待期間，過期分數也不得重新出現
    await waitFor(() => {
      expect(reload).toHaveProperty("disabled", false);
      expect(screen.queryByText(/載入中…/)).toBeNull();
    });
    fireEvent.click(reload);
    expect(screen.queryByRole("row", { name: /無 AIS 目標/ })).toBeNull();
    await waitFor(() => {
      expect(reload).toHaveProperty("disabled", false);
      expect(screen.queryByText(/載入中…/)).toBeNull();
    });
  });

  it("重新載入按鈕在載入中不停用，焦點不遺失", async () => {
    stubApi();
    render(<SystemPage />);
    await screen.findByRole("row", { name: /無 AIS 目標/ });
    const reload = screen.getByRole<HTMLButtonElement>("button", { name: "重新載入" });
    reload.focus();

    fireEvent.click(reload);

    expect(screen.getByText("感測站狀態載入中…")).toBeTruthy();
    expect(reload.disabled).toBe(false);
    expect(document.activeElement).toBe(reload);
    await waitFor(() => expect(screen.queryByText(/載入中…/)).toBeNull());
    expect(document.activeElement).toBe(reload);
  });

  it("評估前置條件訊息以中文名稱指稱階段", async () => {
    stubApi({
      evaluation: () =>
        failure(409, "stage_prerequisite", "請對批次 b1 依序執行 enrich_correlate 與 serve"),
    });
    render(<SystemPage />);

    expect(
      await screen.findByText("尚無法評估：請對批次 b1 依序執行「特徵與關聯」與「服務與事件」"),
    ).toBeTruthy();
  });

  it("切換批次時請求該批次的評估", async () => {
    const scoreFor = (precision: number) => ({
      event_type: "dark_target" as const,
      tp: 1,
      fp: 0,
      fn: 0,
      precision,
      recall: 1,
      passed: true,
    });
    const fetchMock = stubApi({
      batches: () => json({ items: [batch("batch-2"), batch("batch-1")], total: 2 }),
      evaluation: (id) =>
        json(report(id, { scores: [scoreFor(id === "batch-2" ? 0.921 : 0.834)] })),
    });
    render(<SystemPage />);
    await screen.findByRole("row", { name: /無 AIS 目標/ });
    expect(screen.getByText("0.921")).toBeTruthy();
    expect(evaluationCalls(fetchMock)).toEqual(["/api/evaluation/report?batch_id=batch-2"]);

    fireEvent.change(screen.getByRole("combobox", { name: "評估批次" }), {
      target: { value: "batch-1" },
    });

    expect(await screen.findByText("評估對象批次：batch-1")).toBeTruthy();
    expect(await screen.findByText("0.834")).toBeTruthy();
    expect(screen.queryByText("0.921")).toBeNull();
    expect(evaluationCalls(fetchMock)).toContain("/api/evaluation/report?batch_id=batch-1");
  });

  /** 先手動選較舊的批次，再重新載入一份已不含它的清單 */
  async function dropChosenBatch(remaining: string[] = ["batch-3"]) {
    let ids = ["batch-2", "batch-1"];
    const fetchMock = stubApi({
      batches: () => json({ items: ids.map(batch), total: ids.length }),
    });
    render(<SystemPage />);
    await screen.findByRole("row", { name: /無 AIS 目標/ });
    fireEvent.change(screen.getByRole("combobox", { name: "評估批次" }), {
      target: { value: "batch-1" },
    });
    await screen.findByRole("row", { name: /無 AIS 目標/ });

    ids = remaining;
    fetchMock.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "重新載入" }));
    await waitFor(() => expect(screen.queryByText(/載入中…/)).toBeNull());
    return fetchMock;
  }

  it("手動選取的批次掉出清單時不換批，並註明", async () => {
    const fetchMock = await dropChosenBatch();

    const select = screen.getByRole<HTMLSelectElement>("combobox", { name: "評估批次" });
    expect(select.value).toBe("batch-1");
    expect(select.selectedOptions[0].textContent).toBe("batch-1（不在目前載入的清單中）");
    expect(screen.getByText("評估對象批次：batch-1")).toBeTruthy();
    expect(screen.getByText(/以下評估仍屬於批次 batch-1/)).toBeTruthy();
    expect(screen.getByRole("row", { name: /無 AIS 目標/ })).toBeTruthy();
    expect(evaluationCalls(fetchMock)).toEqual(["/api/evaluation/report?batch_id=batch-1"]);
  });

  it("掉出清單後可改選其他批次，註記隨之消失", async () => {
    const fetchMock = await dropChosenBatch();

    const select = screen.getByRole("combobox", { name: "評估批次" });
    select.focus();
    fireEvent.change(select, { target: { value: "batch-3" } });

    expect(await screen.findByText("評估對象批次：batch-3")).toBeTruthy();
    expect(screen.queryByText(/不在目前載入的清單中/)).toBeNull();
    expect(evaluationCalls(fetchMock)).toContain("/api/evaluation/report?batch_id=batch-3");
    expect(screen.getByRole("combobox", { name: "評估批次" })).toBe(select);
    expect(document.activeElement).toBe(select);
  });

  it("重新載入後清單為空時，不顯示選單與互相矛盾的訊息", async () => {
    await dropChosenBatch([]);

    expect(screen.getByText(/以下評估仍屬於批次 batch-1/)).toBeTruthy();
    expect(screen.queryByText(/目前沒有資料批次/)).toBeNull();
    expect(screen.queryByRole("combobox", { name: "評估批次" })).toBeNull();
    expect(screen.getByRole("row", { name: /無 AIS 目標/ })).toBeTruthy();
  });

  it("未手動選取時，重新載入後跟著較新的批次", async () => {
    let ids = ["batch-2"];
    stubApi({ batches: () => json({ items: ids.map(batch), total: ids.length }) });
    render(<SystemPage />);
    await screen.findByText("評估對象批次：batch-2");

    ids = ["batch-3", "batch-2"];
    fireEvent.click(screen.getByRole("button", { name: "重新載入" }));

    expect(await screen.findByText("評估對象批次：batch-3")).toBeTruthy();
    expect(screen.queryByText(/不在目前載入的清單中/)).toBeNull();
  });

  it("沒有批次時不送出評估請求", async () => {
    const fetchMock = stubApi({ batches: () => json({ items: [], total: 0 }) });
    render(<SystemPage />);

    expect(await screen.findByText(/目前沒有資料批次/)).toBeTruthy();
    expect(evaluationCalls(fetchMock)).toEqual([]);
  });

  it.each([
    ["stations", "感測站狀態", [/rule-baseline/, /無 AIS 目標/]],
    ["models", "模型統計", [/station-1/, /無 AIS 目標/]],
    ["aisStatus", "AIS 來源狀態", [/station-1/, /rule-baseline/, /無 AIS 目標/]],
    ["aisCoverage", "全球覆蓋網格", [/station-1/, /rule-baseline/, /無 AIS 目標/]],
    ["aisAudit", "來源切換稽核", [/station-1/, /rule-baseline/, /無 AIS 目標/]],
    ["batches", "批次清單", [/station-1/, /rule-baseline/]],
    ["evaluation", "評估報告", [/station-1/, /rule-baseline/]],
  ] as const)("%s 載入失敗時其他區塊仍顯示", async (source, label, rows) => {
    stubApi({ [source]: () => failure(500, "internal_error", "伺服器錯誤") });
    render(<SystemPage />);

    expect((await screen.findByRole("alert")).textContent).toBe(
      `無法載入${label}：伺服器錯誤`,
    );
    for (const name of rows) {
      expect(await screen.findByRole("row", { name })).toBeTruthy();
    }
  });

  it("在系統狀態頁切換 AIS 模式時會帶入角色標頭並重新載入狀態與稽核", async () => {
    let currentMode: "synthetic" | "live" = "synthetic";
    let sentRole = "";
    stubApi({
      aisStatus: () => json({ ...aisStatus, mode: currentMode, is_synthetic: currentMode === "synthetic" }),
      aisMode: (init) => {
        const headers = init?.headers as Record<string, string> | undefined;
        sentRole = headers?.["X-Actor-Role"] ?? "";
        currentMode = "live";
        return json({
          mode: "live",
          is_synthetic: false,
          previous_mode: "synthetic",
          updated_by: "web-user",
          updated_role: sentRole,
          reason: "test",
          updated_at: "2027-01-02T00:00:00Z",
          rf_available: false,
          available_event_types: ["implausible_jump"],
          unavailable_event_types: ["dark_target", "ais_gap", "station_degraded"],
          unavailable_notice: "無 RF",
        });
      },
    });

    render(<SystemPage />);
    fireEvent.click(await screen.findByRole("button", { name: "切換至真實模式" }));

    expect(await screen.findByText("真實模式（無 ground truth 對帳）")).toBeTruthy();
    expect(sentRole).toBe("operator");
  });
});
