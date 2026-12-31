import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { lastValidOffset, Pager } from "./Pager";

interface Options {
  offset?: number;
  total?: number | null;
  loading?: boolean;
}

function renderPager({ offset = 0, total = 50, loading = false }: Options = {}) {
  const onChange = vi.fn<(next: number) => void>();
  render(
    <Pager
      label="測試分頁"
      offset={offset}
      pageSize={20}
      total={total}
      loading={loading}
      onChange={onChange}
    />,
  );
  return onChange;
}

const previous = () => screen.getByRole("button", { name: "上一頁" });
const next = () => screen.getByRole("button", { name: "下一頁" });

describe("Pager", () => {
  it("以群組名稱呈現頁次，按鈕送出前後頁的位移", () => {
    const onChange = renderPager({ offset: 20 });

    expect(screen.getByRole("group", { name: "測試分頁" }).textContent).toContain("第 2 頁");
    fireEvent.click(previous());
    fireEvent.click(next());
    expect(onChange.mock.calls).toEqual([[0], [40]]);
  });

  it.each([
    ["第一頁的上一頁", { offset: 0 }, previous],
    ["末頁的下一頁", { offset: 40 }, next],
    ["載入中的上一頁", { offset: 20, loading: true }, previous],
    ["載入中的下一頁", { offset: 20, loading: true }, next],
    ["總數未知的下一頁", { offset: 20, total: null }, next],
  ])("%s只標 aria-disabled 且不換頁", (_name, options, button) => {
    const onChange = renderPager(options);

    expect(button().getAttribute("aria-disabled")).toBe("true");
    expect(button().matches(":disabled")).toBe(false);
    fireEvent.click(button());
    expect(onChange).not.toHaveBeenCalled();
  });

  it("只有一頁時不顯示", () => {
    renderPager({ total: 20 });

    expect(screen.queryByRole("group")).toBeNull();
  });

  it.each([
    ["總數未知", { total: null }],
    ["不在第一頁", { offset: 20, total: 10 }],
    ["超過一頁", { total: 21 }],
  ])("%s時顯示", (_name, options) => {
    renderPager(options);

    expect(screen.getByRole("group", { name: "測試分頁" })).toBeTruthy();
  });

  it.each([
    [0, 0],
    [1, 0],
    [20, 0],
    [21, 20],
    [40, 20],
    [41, 40],
  ])("總數 %i 筆時最後一個有效位移為 %i", (total, offset) => {
    expect(lastValidOffset(total, 20)).toBe(offset);
  });
});
