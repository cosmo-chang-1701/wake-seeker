import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type {
  AisAuditResponse,
  AisCoverageResponse,
  AisSourcesStatusResponse,
} from "../../api/types";
import type { ApiData } from "../../api/useApiData";
import { AisSourcesSection } from "./AisSourcesSection";

function loaded<T>(data: T): ApiData<T> {
  return {
    data,
    error: null,
    loading: false,
    requestedAt: 1_700_000_000_000,
    reload: vi.fn(),
  };
}

const DIGITRAFFIC_RAW_ATTRIBUTION =
  "Fintraffic / digitraffic.fi, CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/) — normalized";
const BARENTSWATCH_RAW_ATTRIBUTION =
  "BarentsWatch / Kystverket — Norwegian Licence for Open Government Data (NLOD) (https://data.norge.no/nlod)";
const OPEN_WATERS_RAW_ATTRIBUTION =
  "Open Waters AIS (https://openwaters.io/ais/) — <script>raw-text-only</script>";

const syntheticStatus: AisSourcesStatusResponse = {
  mode: "synthetic",
  is_synthetic: true,
  region_id: "taiwan_strait",
  region_label: "台灣海峽",
  merge_mode: false,
  rf_available: true,
  available_event_types: ["dark_target", "ais_gap", "implausible_jump", "station_degraded"],
  unavailable_event_types: [],
  unavailable_notice: null,
  sources: [
    {
      source_name: "digitraffic",
      coverage_type: "official_live",
      implemented: true,
      configured: true,
      requires_credentials: false,
      license_name: "CC BY 4.0",
      attribution: DIGITRAFFIC_RAW_ATTRIBUTION,
      limitations: "芬蘭與波羅的海沿岸。",
    },
    {
      source_name: "barentswatch",
      coverage_type: "official_live",
      implemented: true,
      configured: false,
      requires_credentials: true,
      license_name: "NLOD",
      attribution: BARENTSWATCH_RAW_ATTRIBUTION,
      limitations: "需 OAuth2 憑證。",
    },
    {
      source_name: "open_waters",
      coverage_type: "volunteer_live",
      implemented: true,
      configured: true,
      requires_credentials: false,
      license_name: "Aggregated upstream terms (verbatim attribution)",
      attribution: OPEN_WATERS_RAW_ATTRIBUTION,
      limitations: "可能有快照凍結。",
    },
    {
      source_name: "aishub",
      coverage_type: "volunteer_live",
      implemented: false,
      configured: false,
      requires_credentials: true,
      license_name: "Contribution-based AIS sharing",
      attribution: "AISHub — docs-only placeholder",
      limitations: "僅文件佔位。",
    },
  ],
};

const liveStatus: AisSourcesStatusResponse = {
  ...syntheticStatus,
  mode: "live",
  is_synthetic: false,
  merge_mode: true,
  rf_available: false,
  available_event_types: ["implausible_jump"],
  unavailable_event_types: ["dark_target", "ais_gap", "station_degraded"],
  unavailable_notice:
    "真實 AIS 模式不含 RF 偵測與站台心跳來源，dark_target、ais_gap、station_degraded 暫不可用。",
};

const coverage: AisCoverageResponse = {
  step_deg: 10,
  total_cells: 648,
  covered_cells: 2,
  uncovered_cells: 646,
  cells: [
    {
      cell_id: "60N_020E",
      min_lat: 60,
      max_lat: 70,
      min_lon: 20,
      max_lon: 30,
      has_coverage: true,
      best_source_type: "official_live",
      candidate_sources: ["digitraffic"],
    },
    {
      cell_id: "20N_120E",
      min_lat: 20,
      max_lat: 30,
      min_lon: 120,
      max_lon: 130,
      has_coverage: true,
      best_source_type: "volunteer_live",
      candidate_sources: ["open_waters"],
    },
    {
      cell_id: "00N_150W",
      min_lat: 0,
      max_lat: 10,
      min_lon: -150,
      max_lon: -140,
      has_coverage: false,
      best_source_type: null,
      candidate_sources: [],
    },
  ],
};

const emptyAudit: AisAuditResponse = { items: [], total: 0 };

const populatedAudit: AisAuditResponse = {
  total: 1,
  items: [
    {
      timestamp: "2026-01-01T02:03:04Z",
      region_key: "taiwan_strait",
      previous_source: null,
      new_source: "open_waters",
      reason: "initial_selection",
      consecutive_recovery_hits: 3,
      total_records: 12,
      live_count: 10,
      stale_count: 2,
      expired_count: 0,
      fresh_ratio: 0.83,
      http_status: 200,
      failure_reasons: [],
    },
  ],
};

describe("AisSourcesSection", () => {
  it("合成模式顯示合成徽章、單一來源、RF 可用與完整來源狀態標籤", () => {
    render(
      <AisSourcesSection
        aisStatus={loaded(syntheticStatus)}
        aisCoverage={loaded(coverage)}
        aisAudit={loaded(emptyAudit)}
      />,
    );

    const section = screen.getByRole("region", { name: "AIS 資料來源與覆蓋" });
    expect(within(section).getByText("合成資料（不代表真實船舶）")).toBeTruthy();
    expect(within(section).getByText("單一來源")).toBeTruthy();
    expect(within(section).getByText("可用")).toBeTruthy();
    expect(within(section).queryByText("暫不可用事件類型")).toBeNull();
    // SourceStatus 常駐三個空的 live region，合成模式不應出現非空的 unavailable_notice 提示
    expect(within(section).getAllByRole("status").every((el) => el.textContent === "")).toBe(true);

    expect(within(section).getAllByText("已啟用")).toHaveLength(2);
    expect(within(section).getByText("未設定憑證")).toBeTruthy();
    expect(within(section).getByText("未實作（僅文件）")).toBeTruthy();
    expect(within(section).getByText("目前尚無來源切換紀錄。")).toBeTruthy();
  });

  it("真實模式顯示合併模式、unavailable_notice 與不可用事件類型清單", () => {
    render(
      <AisSourcesSection
        aisStatus={loaded(liveStatus)}
        aisCoverage={loaded(coverage)}
        aisAudit={loaded(emptyAudit)}
      />,
    );

    const section = screen.getByRole("region", { name: "AIS 資料來源與覆蓋" });
    expect(within(section).getByText("真實模式（無 ground truth 對帳）")).toBeTruthy();
    expect(within(section).getByText("合併模式")).toBeTruthy();
    expect(within(section).getByText("不可用")).toBeTruthy();
    const notice = within(section).getByText(liveStatus.unavailable_notice ?? "");
    expect(notice.getAttribute("role")).toBe("status");

    for (const label of [
      "無 AIS 目標（dark_target）",
      "AIS 中斷（ais_gap）",
      "感測站異常（station_degraded）",
    ]) {
      expect(within(section).getByText(label)).toBeTruthy();
    }
  });

  it("Digitraffic 顯示 CC BY 4.0 安全外連，Open Waters 與 BarentsWatch 以純文字原樣保留歸屬聲明", () => {
    const { container } = render(
      <AisSourcesSection
        aisStatus={loaded(syntheticStatus)}
        aisCoverage={loaded(coverage)}
        aisAudit={loaded(emptyAudit)}
      />,
    );

    const ccLink = screen.getByRole("link", { name: "CC BY 4.0" });
    expect(ccLink.getAttribute("href")).toBe("https://creativecommons.org/licenses/by/4.0/");
    expect(ccLink.getAttribute("target")).toBe("_blank");
    expect(ccLink.getAttribute("rel")).toBe("noopener noreferrer");

    const digitrafficRow = screen.getByRole("row", { name: /digitraffic/ });
    expect(within(digitrafficRow).getByText(/Fintraffic \/ digitraffic\.fi，/)).toBeTruthy();
    expect(within(digitrafficRow).getByText(/已正規化/)).toBeTruthy();

    const barentswatchRow = screen.getByRole("row", { name: /barentswatch/ });
    expect(within(barentswatchRow).getByText(BARENTSWATCH_RAW_ATTRIBUTION)).toBeTruthy();

    const openWatersRow = screen.getByRole("row", { name: /open_waters/ });
    expect(within(openWatersRow).getByText(OPEN_WATERS_RAW_ATTRIBUTION)).toBeTruthy();
    // 不可將歸屬聲明當成 HTML 注入執行
    expect(container.querySelector("script")).toBeNull();
  });

  it("全球覆蓋網格清楚區分有覆蓋與無覆蓋格，無覆蓋格不著色為有資料", () => {
    const { container } = render(
      <AisSourcesSection
        aisStatus={loaded(syntheticStatus)}
        aisCoverage={loaded(coverage)}
        aisAudit={loaded(emptyAudit)}
      />,
    );

    expect(screen.getByText(/總格數：648｜有覆蓋格：2｜無覆蓋格：646/)).toBeTruthy();
    expect(screen.getByText("無覆蓋格（未提供即時資料，不繪製為有資料）")).toBeTruthy();

    const svg = container.querySelector('svg[role="img"]');
    expect(svg?.getAttribute("viewBox")).toBe("0 0 504 252");

    const rects = [...container.querySelectorAll("rect[data-cell-id]")];
    // 無覆蓋格必須先於有覆蓋格繪製，避免邊框蓋住有覆蓋格
    expect(rects.map((rect) => rect.getAttribute("data-cell-id"))).toEqual([
      "00N_150W",
      "60N_020E",
      "20N_120E",
    ]);

    const officialCell = container.querySelector('rect[data-cell-id="60N_020E"]');
    const volunteerCell = container.querySelector('rect[data-cell-id="20N_120E"]');
    const uncoveredCell = container.querySelector('rect[data-cell-id="00N_150W"]');

    expect(officialCell?.getAttribute("x")).toBe("280");
    expect(officialCell?.getAttribute("y")).toBe("28");
    expect(officialCell?.getAttribute("data-covered")).toBe("true");
    expect(officialCell?.getAttribute("data-source-type")).toBe("official_live");
    expect(officialCell?.getAttribute("fill")).toBe("#0c5e8c");

    expect(volunteerCell?.getAttribute("x")).toBe("420");
    expect(volunteerCell?.getAttribute("y")).toBe("84");
    expect(volunteerCell?.getAttribute("data-covered")).toBe("true");
    expect(volunteerCell?.getAttribute("data-source-type")).toBe("volunteer_live");
    expect(volunteerCell?.getAttribute("fill")).toBe("#009e73");

    expect(uncoveredCell?.getAttribute("x")).toBe("42");
    expect(uncoveredCell?.getAttribute("y")).toBe("112");
    expect(uncoveredCell?.getAttribute("data-covered")).toBe("false");
    expect(uncoveredCell?.getAttribute("data-source-type")).toBe("none");
    expect(uncoveredCell?.getAttribute("fill")).toBe("transparent");
  });

  it("來源切換稽核有資料時以 UTC 顯示時間並將 null 來源顯示為無", () => {
    render(
      <AisSourcesSection
        aisStatus={loaded(liveStatus)}
        aisCoverage={loaded(coverage)}
        aisAudit={loaded(populatedAudit)}
      />,
    );

    const row = screen.getByRole("row", { name: /taiwan_strait/ });
    expect([...row.children].map((cell) => cell.textContent)).toEqual([
      "2026-01-01 02:03:04 UTC",
      "taiwan_strait",
      "無 → open_waters",
      "initial_selection",
      "3",
    ]);
  });

  it("顯示模式切換按鈕、角色選單、拒絕錯誤訊息與持久化模式稽核紀錄", () => {
    const onSwitchMode = vi.fn();
    const onActorRoleChange = vi.fn();
    const auditWithMode: AisAuditResponse = {
      ...emptyAudit,
      mode_audit: [
        {
          audit_id: "amd-1",
          action: "permission_denied",
          actor: "web-user",
          actor_role: "viewer",
          previous_mode: "synthetic",
          new_mode: "live",
          reason: "無權切換",
          created_at: "2027-01-02T01:00:00Z",
        },
        {
          audit_id: "amd-2",
          action: "mode_changed",
          actor: "web-user",
          actor_role: "operator",
          previous_mode: "synthetic",
          new_mode: "live",
          reason: "切換至真實模式",
          created_at: "2027-01-02T01:05:00Z",
        },
      ],
    };

    render(
      <AisSourcesSection
        aisStatus={loaded(syntheticStatus)}
        aisCoverage={loaded(coverage)}
        aisAudit={loaded(auditWithMode)}
        actorRole="operator"
        onActorRoleChange={onActorRoleChange}
        switchModeError="角色 viewer 無權切換"
        onSwitchMode={onSwitchMode}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "切換至真實模式" }));
    expect(onSwitchMode).toHaveBeenCalledWith("live");

    fireEvent.change(screen.getByRole("combobox", { name: "AIS 模式切換權限角色" }), {
      target: { value: "viewer" },
    });
    expect(onActorRoleChange).toHaveBeenCalledWith("viewer");

    expect(screen.getByRole("alert").textContent).toContain("角色 viewer 無權切換");
    expect(screen.getByText("權限拒絕")).toBeTruthy();
    expect(screen.getByText("模式切換")).toBeTruthy();
    expect(screen.getAllByText("合成資料 → 真實模式")).toHaveLength(2);
  });
});
