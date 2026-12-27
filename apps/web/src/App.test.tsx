import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { App } from "./App";

// 只測外框：頁面內容由後續工作替換，以假頁面呈現 context 中的角色
vi.mock("./pages/MapPage", async () => {
  const { useRole } = await import("./role");
  return { MapPage: () => <p>假地圖頁 {useRole().role}</p> };
});
vi.mock("./pages/EventsPage", async () => {
  const { useRole } = await import("./role");
  return {
    EventsPage: ({ initialEventId }: { initialEventId?: string }) => (
      <p>
        假事件頁 {useRole().role} 指定事件：{initialEventId ?? "無"}
      </p>
    ),
  };
});
vi.mock("./pages/OverviewPage", () => ({ OverviewPage: () => <p>假總覽頁</p> }));
vi.mock("./pages/PipelinePage", () => ({ PipelinePage: () => <p>假管線頁</p> }));
vi.mock("./pages/SystemPage", () => ({ SystemPage: () => <p>假系統頁</p> }));

const currentLinks = () =>
  screen
    .getAllByRole("link")
    .filter((link) => link.getAttribute("aria-current") === "page")
    .map((link) => link.textContent);

function renderAt(hash: string) {
  window.location.hash = hash;
  render(<App />);
}

describe("工作台外框", () => {
  it.each(["", "#/unknown", "#/eventsx"])("網址 hash 為「%s」時顯示總覽", (hash) => {
    renderAt(hash);
    expect(screen.getByText("假總覽頁")).toBeDefined();
    expect(currentLinks()).toEqual(["態勢總覽"]);
  });

  it("五個頁面依序列於導覽，皆標示合成資料且只標記目前頁面", async () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "Harbor Signal Platform" })).toBeDefined();
    const pages = [
      ["態勢地圖", "#/map", /假地圖頁/],
      ["事件清單", "#/events", /假事件頁/],
      ["資料管線", "#/pipeline", /假管線頁/],
      ["系統狀態", "#/system", /假系統頁/],
      ["態勢總覽", "#/overview", /假總覽頁/],
    ] as const;
    expect(screen.getAllByRole("link").map((link) => link.textContent)).toEqual([
      "態勢總覽",
      "態勢地圖",
      "事件清單",
      "資料管線",
      "系統狀態",
    ]);

    for (const [label, hash, content] of pages) {
      fireEvent.click(screen.getByRole("link", { name: label }));
      expect(await screen.findByText(content)).toBeDefined();
      expect(window.location.hash).toBe(hash);
      expect(currentLinks()).toEqual([label]);
      expect(screen.getByText("合成資料")).toBeDefined();
    }
  });

  it("把網址中的事件編號交給事件頁，且隨 hash 改變", async () => {
    renderAt("#/events/evt-0a1b");
    expect(screen.getByText(/指定事件：evt-0a1b/)).toBeDefined();
    expect(currentLinks()).toEqual(["事件清單"]);

    window.location.hash = "#/events/evt-ff02";
    expect(await screen.findByText(/指定事件：evt-ff02/)).toBeDefined();
    window.location.hash = "#/events";
    expect(await screen.findByText(/指定事件：無/)).toBeDefined();
  });

  it.each(["#/events/", "#/events/evt-", "#/events/evt-0A1B", "#/events/evt-12g", "#/events/abc"])(
    "事件編號格式不符（%s）時開啟一般清單",
    (hash) => {
      renderAt(hash);
      expect(screen.getByText(/指定事件：無/)).toBeDefined();
    },
  );

  it("切換角色會更新 context", () => {
    renderAt("#/map");
    expect(screen.getByText("假地圖頁 duty_operator")).toBeDefined();

    fireEvent.change(screen.getByRole("combobox", { name: /操作角色（demo）/ }), {
      target: { value: "data_engineer" },
    });

    expect(screen.getByText("假地圖頁 data_engineer")).toBeDefined();
  });
});
