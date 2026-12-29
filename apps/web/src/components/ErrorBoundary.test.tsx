import { fireEvent, render, screen } from "@testing-library/react";
import { createRef, StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ErrorBoundary } from "./ErrorBoundary";

const failure = new Error("內部細節");
let broken = false;

function Child() {
  if (broken) {
    throw failure;
  }
  return (
    <>
      <p>頁面內容</p>
      <button type="button">頁面內的按鈕</button>
    </>
  );
}

const fallbackRef = createRef<HTMLDivElement>();

const tree = (resetKey: string) => (
  <ErrorBoundary resetKey={resetKey} fallbackRef={fallbackRef}>
    <Child />
  </ErrorBoundary>
);

describe("ErrorBoundary", () => {
  beforeEach(() => {
    broken = true;
    vi.spyOn(console, "error").mockImplementation(() => undefined);
  });
  afterEach(() => vi.restoreAllMocks());

  it("以中文訊息取代出錯的內容，錯誤細節只記錄在主控台", () => {
    render(tree("a"), { wrapper: StrictMode });

    expect(screen.getByRole("alert").textContent).toContain("此頁面發生錯誤");
    expect(document.body.textContent).not.toContain("內部細節");
    expect(console.error).toHaveBeenCalledWith(
      "頁面顯示時發生錯誤",
      failure,
      expect.stringContaining("Child"),
    );
  });

  it("resetKey 不變時重新 render 仍停在錯誤畫面", () => {
    const view = render(tree("a"), { wrapper: StrictMode });
    broken = false;

    view.rerender(tree("a"));

    expect(screen.queryByText("頁面內容")).toBeNull();
    expect(screen.getByRole("alert")).toBeDefined();
  });

  it("resetKey 改變後恢復", () => {
    const view = render(tree("a"), { wrapper: StrictMode });
    broken = false;

    view.rerender(tree("b"));

    expect(screen.getByText("頁面內容")).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("按下重試時若原因仍在，回到錯誤畫面；排除後恢復", () => {
    render(tree("a"), { wrapper: StrictMode });

    fireEvent.click(screen.getByRole("button", { name: "重試" }));
    expect(screen.getByRole("alert")).toBeDefined();

    broken = false;
    fireEvent.click(screen.getByRole("button", { name: "重試" }));
    expect(screen.getByText("頁面內容")).toBeDefined();
  });

  it("按下重試後焦點移到指定元素，不落到 body", () => {
    render(
      <div ref={fallbackRef} tabIndex={-1}>
        {tree("a")}
      </div>,
      { wrapper: StrictMode },
    );
    broken = false;
    const retry = screen.getByRole("button", { name: "重試" });
    retry.focus();

    fireEvent.click(retry);

    expect(document.activeElement).toBe(fallbackRef.current);
  });

  const page = () => (
    <>
      <button type="button">邊界外的按鈕</button>
      <div ref={fallbackRef} tabIndex={-1}>
        {tree("a")}
      </div>
    </>
  );

  it.each([
    ["焦點隨出錯內容消失時移到指定元素", "頁面內的按鈕", () => fallbackRef.current],
    [
      "焦點在邊界外時不搶走",
      "邊界外的按鈕",
      () => screen.getByRole("button", { name: "邊界外的按鈕" }),
    ],
  ])("%s", (_name, focused, expected) => {
    broken = false;
    const view = render(page(), { wrapper: StrictMode });
    screen.getByRole("button", { name: focused }).focus();

    broken = true;
    view.rerender(page());

    expect(screen.getByRole("alert")).toBeDefined();
    expect(document.activeElement).toBe(expected());
  });
});
