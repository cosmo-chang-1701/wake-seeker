import { describe, expect, it, vi } from "vitest";

import {
  ApiError,
  fetchDetections,
  fetchEventDetail,
  fetchEvents,
  fetchVesselTrack,
  fetchVessels,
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
});
