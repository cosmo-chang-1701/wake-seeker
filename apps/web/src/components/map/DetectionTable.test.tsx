import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Detection } from "../../api/types";
import { DetectionTable } from "./DetectionTable";
import { SituationMap } from "./SituationMap";

const matched: Detection = {
  raw_id: "raw-1",
  detection_id: "det-1",
  station_id: "station-1",
  event_time: "2026-01-01T00:00:00Z",
  lat: 24.71,
  lon: 122.31,
  position_uncertainty_m: 300,
  signal_strength_dbm: -60,
  freq_mhz: 162,
  fingerprint_id: "fp-7",
  late_arrival: false,
  clock_offset_ms: 0,
  correlation_status: "matched",
  mmsi: "416000001",
  confidence: null,
  confidence_level: null,
};

const pending: Detection = {
  ...matched,
  raw_id: "raw-2",
  detection_id: "det-2",
  fingerprint_id: null,
  correlation_status: null,
  mmsi: null,
};

const HEADERS = ["偵測編號", "時間", "感測站", "關聯結果", "指紋", "位置"];

async function openTable() {
  fireEvent.click(screen.getByText("以表格檢視 RF 偵測"));
  return screen.findByRole("table", { name: "RF 偵測" });
}

const cells = (row: HTMLElement) => Array.from(row.children, (cell) => cell.textContent);

beforeEach(() => {
  // jsdom 沒有版面配置，給定尺寸 Leaflet 才會繪製向量
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(800);
  vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(600);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("DetectionTable", () => {
  it("收合時不建立列，展開後列出各欄", async () => {
    render(<DetectionTable detections={[matched, pending]} />);
    const details = screen.getByText("以表格檢視 RF 偵測").closest("details");
    expect(details?.open).toBe(false);
    expect(document.querySelector("tr")).toBeNull();

    const table = await openTable();

    expect(within(table).getAllByRole("row").map(cells)).toEqual([
      HEADERS,
      [
        "det-1",
        "2026-01-01 00:00:00 UTC",
        "station-1",
        "已配對 MMSI 416000001",
        "fp-7",
        "24.71000, 122.31000",
      ],
      ["det-2", "2026-01-01 00:00:00 UTC", "station-1", "尚未關聯", "無", "24.71000, 122.31000"],
    ]);
  });

  it("涵蓋地圖提示框的每一項內容", async () => {
    render(
      <>
        <SituationMap
          vessels={[]}
          track={[]}
          detections={[matched]}
          events={[]}
          visibility={{ vessels: true, track: true, detections: true, events: true }}
          readyToFit
          selectedMmsi={null}
          selectedEventId={null}
          onSelectVessel={() => {}}
          onSelectEvent={() => {}}
        />
        <DetectionTable detections={[matched]} />
      </>,
    );
    fireEvent.mouseOver(document.querySelector(".map-detection") as Element);
    const tooltip = document.querySelector(".leaflet-tooltip")?.textContent ?? "";
    const row = within(await openTable()).getAllByRole("row")[1].textContent ?? "";

    const parts = tooltip.split("，");
    expect(parts).toHaveLength(5);
    for (const part of parts) {
      // 提示框的前綴在表格中由欄名表示
      expect(row).toContain(part.replace(/^(RF 偵測|感測站|指紋) /, ""));
    }
  });

  it("摘要可由鍵盤聚焦", () => {
    render(<DetectionTable detections={[matched]} />);
    const toggle = screen.getByText("以表格檢視 RF 偵測");
    // 原生 summary 由瀏覽器處理 Enter 與空白鍵
    expect(toggle.tagName).toBe("SUMMARY");
    toggle.focus();
    expect(document.activeElement).toBe(toggle);
  });

  it("沒有偵測時不顯示", () => {
    const { container } = render(<DetectionTable detections={[]} />);
    expect(container.textContent).toBe("");
  });
});
