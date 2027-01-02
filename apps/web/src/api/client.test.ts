import { describe, expect, it, vi } from "vitest";

import {
  ApiError,
  fetchBatches,
  fetchDashboardSummary,
  fetchDetections,
  fetchEvaluationReport,
  fetchEventDetail,
  fetchEvents,
  fetchModels,
  fetchPipelineRuns,
  fetchQualityReport,
  fetchQuarantine,
  fetchStations,
  fetchVesselTrack,
  fetchVessels,
  isResultUnknown,
  runPipeline,
  submitDisposition,
} from "./client";

function stubFetch(response: Response) {
  const mock = vi.fn<typeof fetch>().mockResolvedValue(response);
  vi.stubGlobal("fetch", mock);
  return mock;
}

const emptyList = () => Response.json({ items: [], total: 0 });

describe("API client", () => {
  it("回傳型別化的資料", async () => {
    stubFetch(Response.json({ items: [{ mmsi: "000000001" }], total: 1 }));

    const vessels = await fetchVessels();

    expect(vessels.total).toBe(1);
    expect(vessels.items[0]?.mmsi).toBe("000000001");
  });

  it("把統一錯誤格式轉成帶代碼的 ApiError", async () => {
    stubFetch(
      Response.json({ error: { code: "event_not_found", message: "找不到事件" } }, { status: 404 }),
    );

    const failure = fetchEventDetail("e1");

    await expect(failure).rejects.toBeInstanceOf(ApiError);
    await expect(failure).rejects.toMatchObject({
      status: 404,
      code: "event_not_found",
      message: "找不到事件",
    });
  });

  it("HTML 錯誤頁也轉成 ApiError", async () => {
    stubFetch(new Response("<html>Bad Gateway</html>", { status: 502 }));

    await expect(fetchVessels()).rejects.toMatchObject({
      name: "ApiError",
      status: 502,
      code: "invalid_response",
    });
  });

  it("fetch 失敗時轉成網路錯誤", async () => {
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockRejectedValue(new TypeError("failed")));

    await expect(fetchVessels()).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      code: "network_error",
    });
  });

  it.each([
    [502, "upstream_unavailable", "後端服務暫時無法連線。", true],
    [504, "upstream_timeout", "後端處理逾時，操作可能仍在執行；重送前請先確認結果。", true],
    [413, "payload_too_large", "上傳內容超過大小上限。", false],
    [409, "event_status_conflict", "conflict", false],
    // 共用定義不含 500：管線重跑仍回報失敗，只有處置流程另行從嚴
    [500, "internal_error", "伺服器發生未預期的錯誤", false],
  ])("HTTP %i %s 是否屬於結果不明", async (status, code, message, unknown) => {
    stubFetch(Response.json({ error: { code, message } }, { status }));

    const error = await fetchVessels().then(
      () => null,
      (cause: unknown) => cause,
    );

    expect(error).toBeInstanceOf(ApiError);
    expect(isResultUnknown(error as ApiError)).toBe(unknown);
  });

  it("主動取消時保留 AbortError", async () => {
    const controller = new AbortController();
    controller.abort();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>().mockRejectedValue(new DOMException("aborted", "AbortError")),
    );

    await expect(fetchVessels(controller.signal)).rejects.toMatchObject({ name: "AbortError" });
  });

  it("對識別碼與查詢值做 URL 編碼，未設定的條件不送出", async () => {
    const mock = stubFetch(emptyList());
    await fetchVesselTrack("a/b?c", { from: "2026-01-01T00:00:00.000Z" });
    mock.mockResolvedValue(emptyList());
    await fetchEvents({ batch_id: "x&y=1", status: undefined, include_superseded: false, offset: 0 });
    mock.mockResolvedValue(emptyList());
    await fetchDetections({ from: "" });
    mock.mockResolvedValue(emptyList());
    await fetchEventDetail("e/1 #");

    expect(mock.mock.calls.map(([url]) => url)).toEqual([
      "/api/vessels/a%2Fb%3Fc/track?from=2026-01-01T00%3A00%3A00.000Z",
      "/api/events?batch_id=x%26y%3D1&include_superseded=false&offset=0",
      "/api/detections",
      "/api/events/e%2F1%20%23",
    ]);
  });

  it("以 JSON 送出處置", async () => {
    const mock = stubFetch(Response.json({}, { status: 201 }));
    const body = {
      status: "confirmed",
      expected_status: "pending",
      operator_role: "duty_operator",
      note: "",
    } as const;

    await submitDisposition("e/1", body);

    const [url, init] = mock.mock.calls[0] ?? [];
    expect(url).toBe("/api/events/e%2F1/disposition");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBe(JSON.stringify(body));
  });

  it.each([
    ["總覽指標", () => fetchDashboardSummary(), "/api/dashboard/summary"],
    ["感測站", () => fetchStations(), "/api/stations"],
    ["模型", () => fetchModels(), "/api/models"],
    ["批次", () => fetchBatches(), "/api/batches"],
    ["批次分頁", () => fetchBatches({ limit: 10, offset: 0 }), "/api/batches?limit=10&offset=0"],
    [
      "執行紀錄",
      () => fetchPipelineRuns({ batch_id: "batch-1", limit: 5, offset: 10 }),
      "/api/pipeline/runs?batch_id=batch-1&limit=5&offset=10",
    ],
    ["品質報告", () => fetchQualityReport("a&b"), "/api/quality/report?batch_id=a%26b"],
    [
      "隔離資料",
      () => fetchQuarantine({ batch_id: "batch-1", limit: 20, offset: 40 }),
      "/api/quarantine?batch_id=batch-1&limit=20&offset=40",
    ],
    ["評估報告", () => fetchEvaluationReport("batch-1"), "/api/evaluation/report?batch_id=batch-1"],
  ])("%s：以 GET 查詢", async (_name, call, expected) => {
    const mock = stubFetch(emptyList());

    await call();

    const [url, init] = mock.mock.calls[0] ?? [];
    expect(url).toBe(expected);
    expect(init?.method).toBeUndefined();
    expect(init?.body).toBeUndefined();
  });

  it.each([
    [undefined, { batch_id: "batch-1" }],
    ["serve", { batch_id: "batch-1", stage: "serve" }],
  ] as const)("重跑管線（階段：%s）", async (stage, expected) => {
    const mock = stubFetch(Response.json({}));

    await runPipeline("batch-1", stage);

    const [url, init] = mock.mock.calls[0] ?? [];
    expect(url).toBe("/api/pipeline/run");
    expect(init?.method).toBe("POST");
    expect(init?.headers).toMatchObject({ "Content-Type": "application/json" });
    expect(JSON.parse(String(init?.body))).toStrictEqual(expected);
  });
});
