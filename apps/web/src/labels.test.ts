import { describe, expect, it } from "vitest";

import { formatTime } from "./labels";

describe("formatTime", () => {
  it("以 UTC 顯示並標明時區", () => {
    expect(formatTime("2026-01-02T03:04:05.678Z")).toBe("2026-01-02 03:04:05 UTC");
  });
});
