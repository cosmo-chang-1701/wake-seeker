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
  return { EventsPage: () => <p>假事件頁 {useRole().role}</p> };
});

describe("工作台外框", () => {
  it("兩個頁面都標示合成資料，且可用導覽切換", async () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "Harbor Signal Platform" })).toBeDefined();
    expect(screen.getByText("合成資料")).toBeDefined();
    expect(screen.getByText(/假地圖頁/)).toBeDefined();

    fireEvent.click(screen.getByRole("link", { name: "事件清單" }));

    expect(await screen.findByText(/假事件頁/)).toBeDefined();
    expect(screen.getByText("合成資料")).toBeDefined();
    expect(screen.getByRole("link", { name: "事件清單" }).getAttribute("aria-current")).toBe("page");

    fireEvent.click(screen.getByRole("link", { name: "態勢地圖" }));
    expect(await screen.findByText(/假地圖頁/)).toBeDefined();
  });

  it("切換角色會更新 context", () => {
    render(<App />);
    expect(screen.getByText("假地圖頁 duty_operator")).toBeDefined();

    fireEvent.change(screen.getByRole("combobox", { name: /操作角色（demo）/ }), {
      target: { value: "data_engineer" },
    });

    expect(screen.getByText("假地圖頁 data_engineer")).toBeDefined();
  });
});
