import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { EventDetails } from "../../api/types";
import { EventTypeDetails } from "./EventTypeDetails";

type JumpDetails = Extract<EventDetails, { kind: "implausible_jump" }>;

const SPEED_THRESHOLD = "跳變判定門檻（船型航速上限的倍數）";
const DISTANCE_THRESHOLD = "跳變判定門檻（同時刻容許距離）";

const ordinary: JumpDetails = {
  kind: "implausible_jump",
  implied_speed_kn: 120,
  speed_limit_kn: 75,
  distance_m: 5000,
  elapsed_s: 60,
  same_time_tolerance_m: null,
};
const sameTime: JumpDetails = {
  ...ordinary,
  implied_speed_kn: null,
  elapsed_s: 0,
  same_time_tolerance_m: 500,
};

function valueOf(term: string): string | null | undefined {
  return screen.getByText(term).nextElementSibling?.textContent;
}

describe("不合理跳變明細", () => {
  it("可推估航速時顯示航速門檻", () => {
    render(<EventTypeDetails details={ordinary} />);

    expect(valueOf("推估航速")).toBe("120 節");
    expect(valueOf(SPEED_THRESHOLD)).toBe("75 節");
    expect(valueOf("位移距離")).toBe("5,000 公尺");
    expect(valueOf("經過時間")).toBe("60 秒");
    expect(screen.queryByText(DISTANCE_THRESHOLD)).toBeNull();
  });

  it("同時刻跳變顯示距離門檻，不顯示航速門檻", () => {
    render(<EventTypeDetails details={sameTime} />);

    expect(valueOf("推估航速")).toBe("無法計算（兩筆定位時間相同）");
    expect(valueOf("位移距離")).toBe("5,000 公尺");
    expect(valueOf("經過時間")).toBe("0 秒");
    expect(valueOf(DISTANCE_THRESHOLD)).toBe("500 公尺");
    expect(screen.queryByText(SPEED_THRESHOLD)).toBeNull();
  });

  it("舊事件未記錄距離門檻時提示重跑階段", () => {
    render(<EventTypeDetails details={{ ...sameTime, same_time_tolerance_m: null }} />);

    expect(valueOf("推估航速")).toBe("無法計算（兩筆定位時間相同）");
    expect(valueOf("位移距離")).toBe("5,000 公尺");
    expect(valueOf("經過時間")).toBe("0 秒");
    expect(valueOf(DISTANCE_THRESHOLD)).toBe("未記錄（事件仍成立時，重跑「服務與事件」階段後顯示）");
    expect(screen.queryByText(SPEED_THRESHOLD)).toBeNull();
  });
});
