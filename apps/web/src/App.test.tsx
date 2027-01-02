import { fireEvent, render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";

// 讓測試決定假頁面是否拋出例外
const broken = vi.hoisted(() => ({ map: false, list: false, eventId: "" }));

// 只測外框：頁面內容由後續工作替換，以假頁面呈現 context 中的角色
vi.mock("./pages/MapPage", async () => {
  const { useRole } = await import("./role");
  const { useDispositions } = await import("./dispositions");
  return {
    MapPage: function FakeMapPage() {
      const { role } = useRole();
      const { notify } = useDispositions();
      if (broken.map) {
        throw new Error("內部細節");
      }
      const request = {
        status: "confirmed",
        expected_status: "pending",
        operator_role: role,
        note: "",
      } as const;
      return (
        <>
          <p>假地圖頁 {role}</p>
          <button
            type="button"
            onClick={() =>
              notify({ eventId: "evt-0000000000000a1b", request, kind: "success", message: "" })
            }
          >
            產生通知
          </button>
        </>
      );
    },
  };
});
vi.mock("./pages/EventsPage", async () => {
  const { useRole } = await import("./role");
  return {
    EventsPage: function FakeEventsPage({
      initialEventId,
      initialStatus,
    }: {
      initialEventId?: string;
      initialStatus?: string;
    }) {
      const { role } = useRole();
      if (broken.list || initialEventId === broken.eventId) {
        throw new Error("內部細節");
      }
      return (
        <>
          <p>
            假事件頁 {role} 指定事件：{initialEventId ?? "無"}
          </p>
          <p>指定狀態：{initialStatus ?? "無"}</p>
          <input aria-label="頁面內的輸入" />
        </>
      );
    },
  };
});
vi.mock("./pages/OverviewPage", () => ({ OverviewPage: () => <p>假總覽頁</p> }));
vi.mock("./pages/TracksPage", () => ({ TracksPage: () => <p>假航跡本體頁</p> }));
vi.mock("./pages/PipelinePage", () => ({ PipelinePage: () => <p>假管線頁</p> }));
vi.mock("./pages/SystemPage", () => ({ SystemPage: () => <p>假系統頁</p> }));
vi.mock("./pages/WorkflowPage", () => ({ WorkflowPage: () => <p>假工作流頁</p> }));

const currentLinks = () =>
  screen
    .getAllByRole("link")
    .filter((link) => link.getAttribute("aria-current") === "page")
    .map((link) => link.textContent);

function renderAt(hash: string) {
  window.location.hash = hash;
  render(<App />, { wrapper: StrictMode });
}

describe("工作台外框", () => {
  it.each(["", "#/unknown", "#/eventsx"])("網址 hash 為「%s」時顯示總覽", (hash) => {
    renderAt(hash);
    expect(screen.getByText("假總覽頁")).toBeDefined();
    expect(currentLinks()).toEqual(["態勢總覽"]);
  });

  it("七個頁面依序列於導覽，皆標示合成資料且只標記目前頁面", async () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "Harbor Signal Platform" })).toBeDefined();
    const pages = [
      ["態勢地圖", "#/map", /假地圖頁/],
      ["航跡本體", "#/tracks", /假航跡本體頁/],
      ["事件清單", "#/events", /假事件頁/],
      ["資料管線", "#/pipeline", /假管線頁/],
      ["系統狀態", "#/system", /假系統頁/],
      ["工作流與方案", "#/workflow", /假工作流頁/],
      ["態勢總覽", "#/overview", /假總覽頁/],
    ] as const;
    expect(screen.getAllByRole("link").map((link) => link.textContent)).toEqual([
      "態勢總覽",
      "態勢地圖",
      "航跡本體",
      "事件清單",
      "資料管線",
      "系統狀態",
      "工作流與方案",
    ]);

    for (const [label, hash, content] of pages) {
      fireEvent.click(screen.getByRole("link", { name: label }));
      expect(await screen.findByText(content)).toBeDefined();
      expect(window.location.hash).toBe(hash);
      expect(currentLinks()).toEqual([label]);
      expect(screen.getByText("合成資料")).toBeDefined();
      expect(document.title).toBe(`${label}｜Harbor Signal Platform（合成資料）`);
    }
  });

  it("把網址中的事件編號交給事件頁，且隨 hash 改變", async () => {
    renderAt("#/events/evt-0000000000000a1b");
    expect(screen.getByText(/指定事件：evt-0000000000000a1b/)).toBeDefined();
    expect(currentLinks()).toEqual(["事件清單"]);
    expect(document.title).toBe("事件清單｜Harbor Signal Platform（合成資料）");

    window.location.hash = "#/events/evt-000000000000ff02";
    expect(await screen.findByText(/指定事件：evt-000000000000ff02/)).toBeDefined();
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

  it.each([
    "#/events/evt-000000000000a1b",
    "#/events/evt-00000000000000a1b",
    "#/events/evt-0000000000000A1B",
  ])("事件編號不是 16 位小寫十六進位（%s）時開啟一般清單", (hash) => {
    renderAt(hash);
    expect(screen.getByText(/指定事件：無/)).toBeDefined();
    expect(currentLinks()).toEqual(["事件清單"]);
  });

  it.each([
    ["#/events?status=pending", "pending"],
    ["#/events?status=false_positive", "false_positive"],
    ["#/events?status=bogus", "無"],
    ["#/events?status=toString", "無"],
    ["#/events?type=ais_gap", "無"],
    ["#/events?status=pending&type=ais_gap", "無"],
    ["#/events?", "無"],
  ])("%s：只接受已知狀態", (hash, status) => {
    renderAt(hash);
    expect(screen.getByText(`指定狀態：${status}`)).toBeDefined();
    expect(currentLinks()).toEqual(["事件清單"]);
  });

  it("切換角色會更新 context", () => {
    renderAt("#/map");
    expect(screen.getByText("假地圖頁 duty_operator")).toBeDefined();

    fireEvent.change(screen.getByRole("combobox", { name: /操作角色（示範）/ }), {
      target: { value: "data_engineer" },
    });

    expect(screen.getByText("假地圖頁 data_engineer")).toBeDefined();
  });

  it("左側指揮軌即時按鈕可切換合成與真實模式，並同步更新徽章與標題", async () => {
    const fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
      if (input === "/api/ais-sources/status") {
        return new Response(JSON.stringify({ mode: "synthetic" }), { status: 200 });
      }
      if (input === "/api/ais-sources/mode") {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as { mode: "synthetic" | "live" };
        expect(init?.headers).toMatchObject({ "X-Actor-Role": "operator" });
        return new Response(
          JSON.stringify({
            mode: parsed.mode,
            is_synthetic: parsed.mode === "synthetic",
            previous_mode: parsed.mode === "live" ? "synthetic" : "live",
            updated_by: "web-user",
            updated_role: "operator",
            reason: "test",
            updated_at: "2027-01-02T00:00:00Z",
            rf_available: parsed.mode === "synthetic",
            available_event_types: ["implausible_jump"],
            unavailable_event_types: [],
            unavailable_notice: null,
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    try {
      renderAt("#/overview");
      fireEvent.click(screen.getByRole("button", { name: "切至真實模式" }));
      expect(await screen.findByText("真實模式")).toBeDefined();
      expect(screen.getByRole("button", { name: "切至合成模式" })).toBeDefined();
      expect(document.title).toBe("態勢總覽｜Harbor Signal Platform（真實模式・無對帳）");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("切換模式遭 403 拒絕時顯示錯誤訊息並維持合成資料狀態", async () => {
    const fetchMock = vi.fn(async (input: string) => {
      if (input === "/api/ais-sources/status") {
        return new Response(JSON.stringify({ mode: "synthetic" }), { status: 200 });
      }
      if (input === "/api/ais-sources/mode") {
        return new Response(
          JSON.stringify({ error: { code: "permission_denied", message: "角色 viewer 無權切換" } }),
          { status: 403 },
        );
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    try {
      renderAt("#/overview");
      fireEvent.click(screen.getByRole("button", { name: "切至真實模式" }));
      expect((await screen.findByRole("alert")).textContent).toBe("角色 viewer 無權切換");
      expect(screen.getByText("合成資料")).toBeDefined();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("頁面發生例外", () => {
  const failureMessage = /此頁面發生錯誤/;

  beforeEach(() => {
    broken.map = false;
    broken.list = false;
    broken.eventId = "evt-0000000000000bad";
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    return () => vi.restoreAllMocks();
  });

  it("保留頁首、合成資料標示與處置通知，且可改看其他頁面", async () => {
    renderAt("#/map");
    fireEvent.click(screen.getByRole("button", { name: "產生通知" }));
    broken.map = true;
    fireEvent.change(screen.getByRole("combobox", { name: /操作角色/ }), {
      target: { value: "data_engineer" },
    });

    expect(screen.getByRole("alert").textContent).toMatch(failureMessage);
    expect(screen.queryByText(/內部細節/)).toBeNull();
    expect(screen.getByRole("heading", { name: "Harbor Signal Platform" })).toBeDefined();
    expect(screen.getByText("合成資料")).toBeDefined();
    expect(screen.getByRole("link", { name: "事件 evt-0000000000000a1b" })).toBeDefined();

    fireEvent.click(screen.getByRole("link", { name: "資料管線" }));
    expect(await screen.findByText("假管線頁")).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("重試按鈕在原因排除後恢復頁面", () => {
    broken.map = true;
    renderAt("#/map");

    broken.map = false;
    const retry = screen.getByRole("button", { name: "重試" });
    retry.focus();
    fireEvent.click(retry);
    expect(document.activeElement).toBe(screen.getByRole("main"));

    expect(screen.getByText(/假地圖頁/)).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("同一頁面內切換到另一個事件時離開錯誤狀態", async () => {
    renderAt("#/events/evt-0000000000000bad");
    expect(screen.getByRole("alert").textContent).toMatch(failureMessage);

    window.location.hash = "#/events/evt-0000000000000a1b";

    expect(await screen.findByText(/指定事件：evt-0000000000000a1b/)).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("一般清單出錯後，改到狀態連結時離開錯誤狀態", async () => {
    broken.list = true;
    renderAt("#/events");
    expect(screen.getByRole("alert").textContent).toMatch(failureMessage);

    broken.list = false;
    window.location.hash = "#/events?status=pending";

    expect(await screen.findByText("指定狀態：pending")).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("切換路由時才拋出例外，停在錯誤畫面", async () => {
    renderAt("#/events/evt-0000000000000a1b");

    window.location.hash = "#/events/evt-0000000000000bad";

    expect((await screen.findByRole("alert")).textContent).toMatch(failureMessage);
  });

  it("正常切換事件不重新掛載頁面", async () => {
    renderAt("#/events/evt-0000000000000a1b");
    const input = screen.getByRole<HTMLInputElement>("textbox", { name: "頁面內的輸入" });
    fireEvent.change(input, { target: { value: "保留" } });

    window.location.hash = "#/events/evt-000000000000ff02";

    expect(await screen.findByText(/指定事件：evt-000000000000ff02/)).toBeDefined();
    expect(screen.getByRole("textbox", { name: "頁面內的輸入" })).toBe(input);
    expect(input.value).toBe("保留");
  });

  it("網址已是該事件時，點通知仍離開錯誤狀態", async () => {
    renderAt("#/map");
    fireEvent.click(screen.getByRole("button", { name: "產生通知" }));
    broken.eventId = "evt-0000000000000a1b";
    window.location.hash = "#/events/evt-0000000000000a1b";
    await screen.findByRole("alert");

    broken.eventId = "";
    fireEvent.click(screen.getByRole("link", { name: "事件 evt-0000000000000a1b" }));

    expect(screen.getByText(/指定事件：evt-0000000000000a1b/)).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
