import { describe, expect, it } from "vitest";

import { formatTime, localizeStageNames } from "./labels";

describe("formatTime", () => {
  it("以 UTC 顯示並標明時區", () => {
    expect(formatTime("2026-01-02T03:04:05.678Z")).toBe("2026-01-02 03:04:05 UTC");
  });
});

describe("localizeStageNames", () => {
  it.each([
    ["批次 b1 尚未執行 normalize 階段", "批次 b1 尚未執行「正規化」階段"],
    ["最近一次 landing 階段失敗", "最近一次「原始落地」階段失敗"],
    ["請重跑 dedupe_validate", "請重跑「去重與驗證」"],
    [
      "請對批次 b1 依序執行 enrich_correlate 與 serve 後再取得評估報告",
      "請對批次 b1 依序執行「特徵與關聯」與「服務與事件」後再取得評估報告",
    ],
    ["serve 階段", "「服務與事件」階段"],
    ["Run serve.", "Run「服務與事件」."],
  ])("把階段代號「%s」換成中文名稱", (message, expected) => {
    expect(localizeStageNames(message)).toBe(expected);
  });

  it.each([
    "normalize_batch 發生錯誤",
    "server reserve preserve",
    "批次 batch-serve 不存在",
    "無法讀取 serve.py",
    "無法讀取 landing.jsonl",
    "請求 /api/serve 失敗",
    "另一個管線正在執行",
  ])("不更動不是完整代號的文字：%s", (message) => {
    expect(localizeStageNames(message)).toBe(message);
  });
});
