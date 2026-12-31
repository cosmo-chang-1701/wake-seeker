import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "./client";
import { useApiData } from "./useApiData";

interface Call {
  signal: AbortSignal;
  resolve: (value: string) => void;
  reject: (cause: unknown) => void;
}

/** 由測試決定每個請求何時、以何種順序完成 */
function setup() {
  const calls: Call[] = [];
  const load = (signal: AbortSignal) =>
    new Promise<string>((resolve, reject) => {
      calls.push({ signal, resolve, reject });
    });
  const view = renderHook(({ key }) => useApiData(key, load), { initialProps: { key: "a" } });
  const settle = (index: number, run: (call: Call) => void) =>
    act(async () => {
      const call = calls[index];
      if (call === undefined) {
        throw new Error(`沒有第 ${index} 個請求`);
      }
      run(call);
    });
  return { calls, view, settle };
}

describe("useApiData", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  /** 只偽造時鐘，Promise 與 waitFor 仍照常運作 */
  function fakeClock() {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(1_000);
  }

  it("requestedAt 是目前資料所屬請求的送出時間；載入中與失敗都不變", async () => {
    fakeClock();
    const { view, settle } = setup();
    expect(view.result.current.requestedAt).toBeNull();

    vi.setSystemTime(2_000);
    await settle(0, (call) => call.resolve("原資料"));
    expect(view.result.current.requestedAt).toBe(1_000);

    vi.setSystemTime(3_000);
    act(() => view.result.current.reload());
    expect(view.result.current.requestedAt).toBe(1_000);
    await settle(1, (call) => call.reject(new ApiError(500, "internal_error", "失敗")));
    expect(view.result.current.requestedAt).toBe(1_000);

    vi.setSystemTime(4_000);
    act(() => view.result.current.reload());
    vi.setSystemTime(5_000);
    await settle(2, (call) => call.resolve("新資料"));
    expect(view.result.current.requestedAt).toBe(4_000);
  });

  it("首次載入失敗時沒有 requestedAt", async () => {
    const { view, settle } = setup();
    await settle(0, (call) => call.reject(new ApiError(500, "internal_error", "失敗")));
    expect(view.result.current.requestedAt).toBeNull();
  });

  it("key 改變時清除 requestedAt", async () => {
    fakeClock();
    const { view, settle } = setup();
    await settle(0, (call) => call.resolve("a 的資料"));
    expect(view.result.current.requestedAt).toBe(1_000);

    view.rerender({ key: "b" });
    expect(view.result.current.requestedAt).toBeNull();
    view.rerender({ key: "a" });
    expect(view.result.current.requestedAt).toBeNull();
  });

  it("忽略 key 改變後才抵達的舊回應", async () => {
    const { calls, view, settle } = setup();
    view.rerender({ key: "b" });
    expect(calls[0]?.signal.aborted).toBe(true);

    await settle(1, (call) => call.resolve("新"));
    await settle(0, (call) => call.resolve("舊"));

    expect(view.result.current.data).toBe("新");
    expect(view.result.current.loading).toBe(false);
  });

  it("同一 key 重新載入時，載入中與失敗都保留原資料", async () => {
    const { view, settle } = setup();
    await settle(0, (call) => call.resolve("原資料"));

    act(() => view.result.current.reload());
    expect(view.result.current).toMatchObject({ data: "原資料", loading: true });

    await settle(1, (call) => call.reject(new ApiError(500, "internal_error", "失敗")));
    expect(view.result.current).toMatchObject({ data: "原資料", loading: false });
    expect(view.result.current.error?.code).toBe("internal_error");
  });

  it("key 改變時清除資料，切回原 key 也不沿用舊值", async () => {
    const { view, settle } = setup();
    await settle(0, (call) => call.resolve("a 的資料"));

    view.rerender({ key: "b" });
    expect(view.result.current).toMatchObject({ data: null, error: null, loading: true });
    view.rerender({ key: "a" });
    expect(view.result.current).toMatchObject({ data: null, loading: true });
  });

  it("卸載時取消請求", async () => {
    const { calls, view } = setup();
    view.unmount();

    await waitFor(() => expect(calls[0]?.signal.aborted).toBe(true));
  });
});
