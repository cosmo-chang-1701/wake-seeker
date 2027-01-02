import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../../api/client";
import type {
  ItemList,
  TrackAssociation,
  TrackDetail,
  TrackSummary,
  TrackTimelineResponse,
} from "../../api/types";
import type { ApiData } from "../../api/useApiData";
import { ellipseGeoPoints, ellipseSvgPoints } from "./ellipse";
import {
  TrackWorkbenchSection,
  type TrackWorkbenchSectionProps,
} from "./TrackWorkbenchSection";

function makeApiData<T>(data: T | null, overrides: Partial<ApiData<T>> = {}): ApiData<T> {
  return {
    data,
    error: null,
    loading: false,
    requestedAt: data === null ? null : 1,
    reload: vi.fn(),
    ...overrides,
  };
}

const TRACK_A: TrackSummary = {
  track_id: "trk-00000000000000a1",
  status: "tentative",
  vessel_mmsi: "999000101",
  emitter_id: "emt-00000000000000f1",
  last_lat: 24.105,
  last_lon: 120.11,
  last_sog: 10.2,
  last_cog: 90,
  last_position_at: "2026-01-01T00:05:00Z",
  last_position_at_ms: 1767225900000,
  last_source: "digitraffic",
  last_station: "FIN-HEL-1",
  last_age_s: 12.5,
  uncertainty_ellipse: {
    semi_major_m: 120,
    semi_minor_m: 60,
    bearing_deg: 45,
  },
  confidence: 0.88,
  created_by: "system:ontology_sync",
  created_at: "2026-01-01T00:06:00Z",
  updated_at: "2026-01-01T00:06:00Z",
  reason: "ontology_sync:batch-0000000000000001",
  merged_into_track_id: null,
  schema_version: 1,
  detection_count: 2,
};

const TRACK_B: TrackSummary = {
  ...TRACK_A,
  track_id: "trk-00000000000000b2",
  status: "confirmed",
  vessel_mmsi: "999000202",
  emitter_id: null,
  last_source: "synthetic",
  last_station: "ST-2",
  last_age_s: 4.0,
  detection_count: 1,
};

const DETAIL_A: TrackDetail = {
  track: TRACK_A,
  uncertainty_ellipse: TRACK_A.uncertainty_ellipse,
  detections: [
    {
      detection_id: "det-0000000000000001",
      raw_id: "raw-0000000000000001",
      source: "digitraffic",
      station: "FIN-HEL-1",
      position_at: "2026-01-01T00:00:00Z",
      position_at_ms: 1767225600000,
      received_at: "2026-01-01T00:00:10Z",
      age_s: 10.0,
      lat: 24.1,
      lon: 120.1,
      sog: 10,
      cog: 90,
      confidence: 1,
      original_track_id: "trk-00000000000000a1",
      current_track_id: "trk-00000000000000a1",
      emitter_id: null,
      mmsi: "999000101",
      created_at: "2026-01-01T00:06:00Z",
      schema_version: 1,
    },
    {
      detection_id: "det-0000000000000002",
      raw_id: "raw-0000000000000002",
      source: "rf",
      station: "ST-1",
      position_at: "2026-01-01T00:05:00Z",
      position_at_ms: 1767225900000,
      received_at: "2026-01-01T00:05:12Z",
      age_s: 12.5,
      lat: 24.105,
      lon: 120.11,
      sog: null,
      cog: null,
      confidence: 0.76,
      original_track_id: "trk-00000000000000c3",
      current_track_id: "trk-00000000000000a1",
      emitter_id: "emt-00000000000000f1",
      mmsi: "999000101",
      created_at: "2026-01-01T00:06:00Z",
      schema_version: 1,
    },
  ],
  events: [],
  associations: [],
  lineage: [
    {
      lineage_id: "lin-0000000000000001",
      event_kind: "create",
      primary_track_id: TRACK_A.track_id,
      secondary_track_id: null,
      detection_ids: ["det-0000000000000001"],
      previous_snapshot: { tracks: [], detections: [], associations: [] },
      new_snapshot: { tracks: [], detections: [], associations: [] },
      reverted_lineage_id: null,
      actor: "system:ontology_sync",
      reason: "initial sync",
      confidence: 0.88,
      created_at: "2026-01-01T00:06:00Z",
      schema_version: 1,
    },
    {
      lineage_id: "lin-0000000000000002",
      event_kind: "merge",
      primary_track_id: TRACK_A.track_id,
      secondary_track_id: "trk-00000000000000c3",
      detection_ids: ["det-0000000000000002"],
      previous_snapshot: { tracks: [], detections: [], associations: [] },
      new_snapshot: { tracks: [], detections: [], associations: [] },
      reverted_lineage_id: null,
      actor: "operator:duty1",
      reason: "manual merge",
      confidence: null,
      created_at: "2026-01-01T00:07:00Z",
      schema_version: 1,
    },
  ],
};

const TIMELINE_A: TrackTimelineResponse = {
  track_id: TRACK_A.track_id,
  total: 1,
  items: [
    {
      entry_kind: "detection",
      timestamp: "2026-01-01T00:00:00Z",
      summary: "digitraffic 偵測 (24.10000, 120.10000)",
      source: "digitraffic",
      station: "FIN-HEL-1",
      position_at: "2026-01-01T00:00:00Z",
      age_s: 10.0,
      actor: null,
      reference_id: "det-0000000000000001",
      details: {
        raw_id: "raw-0000000000000001",
        original_track_id: TRACK_A.track_id,
        current_track_id: TRACK_A.track_id,
      },
    },
  ],
};

const ASSOC_1: TrackAssociation = {
  association_id: "asc-0000000000000001",
  track_id: TRACK_A.track_id,
  vessel_mmsi: "999000101",
  emitter_id: "emt-00000000000000f1",
  status: "suggested",
  confidence: 0.91,
  reason: "co-located AIS+RF emitter suggestion",
  evidence: {
    source: "rf",
    station: "ST-1",
    position_at: "2026-01-01T00:05:00Z",
    age_s: 12.5,
  },
  proposed_by: "system:ontology_sync",
  proposed_at: "2026-01-01T00:06:00Z",
  decided_by: null,
  decided_at: null,
  decision_reason: null,
  schema_version: 1,
};

function makeProps(
  overrides: Partial<TrackWorkbenchSectionProps> = {},
): TrackWorkbenchSectionProps {
  return {
    tracks: makeApiData<ItemList<TrackSummary>>({ items: [TRACK_A, TRACK_B], total: 2 }),
    includeClosed: false,
    onIncludeClosedChange: vi.fn(),
    selectedTrackId: TRACK_A.track_id,
    onSelectTrack: vi.fn(),
    detail: makeApiData(DETAIL_A),
    timeline: makeApiData(TIMELINE_A),
    associations: makeApiData<ItemList<TrackAssociation>>({ items: [ASSOC_1], total: 1 }),
    onStatusChange: vi.fn().mockResolvedValue(undefined),
    onMergeTracks: vi.fn().mockResolvedValue(undefined),
    onSplitTrack: vi.fn().mockResolvedValue(undefined),
    onRevertLineage: vi.fn().mockResolvedValue(undefined),
    onDecideAssociation: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
}

describe("ellipse geometry helpers", () => {
  it("ellipseSvgPoints respects north-clockwise bearing and aspect ratio", () => {
    const northPoints = ellipseSvgPoints(100, 50, 0, 50, 50, 40, 4)
      .split(" ")
      .map((pair) => pair.split(",").map(Number));
    expect(northPoints).toHaveLength(4);
    expect(northPoints[0][0]).toBeCloseTo(50, 1);
    expect(northPoints[0][1]).toBeCloseTo(10, 1);
    expect(northPoints[1][0]).toBeCloseTo(70, 1);
    expect(northPoints[1][1]).toBeCloseTo(50, 1);

    const eastPoints = ellipseSvgPoints(100, 50, 90, 50, 50, 40, 4)
      .split(" ")
      .map((pair) => pair.split(",").map(Number));
    expect(eastPoints[0][0]).toBeCloseTo(90, 1);
    expect(eastPoints[0][1]).toBeCloseTo(50, 1);

    const zeroPoints = ellipseSvgPoints(0, 0, 0, 20, 30, 40, 6);
    expect(zeroPoints).not.toContain("NaN");
    expect(zeroPoints.split(" ")).toHaveLength(6);
  });

  it("ellipseGeoPoints generates WGS84 ring aligned to bearing", () => {
    const northRing = ellipseGeoPoints(24, 120, 1000, 500, 0, 4);
    expect(northRing).toHaveLength(4);
    expect(northRing[0][0]).toBeGreaterThan(24);
    expect(northRing[0][1]).toBeCloseTo(120, 6);
    expect(northRing[1][0]).toBeCloseTo(24, 6);
    expect(northRing[1][1]).toBeGreaterThan(120);

    const eastRing = ellipseGeoPoints(24, 120, 1000, 500, 90, 4);
    expect(eastRing[0][0]).toBeCloseTo(24, 6);
    expect(eastRing[0][1]).toBeGreaterThan(120);

    const poleRing = ellipseGeoPoints(90, 0, 100, 50, 0, 8);
    for (const [lat, lon] of poleRing) {
      expect(Number.isFinite(lat)).toBe(true);
      expect(Number.isFinite(lon)).toBe(true);
    }
  });
});

describe("TrackWorkbenchSection", () => {
  it("renders track list, A-stage provenance, uncertainty ellipse SVG, immutable original_track_id, and timeline", () => {
    const props = makeProps();
    render(<TrackWorkbenchSection {...props} />);

    expect(screen.getByRole("heading", { name: "航跡本體工作台" })).toBeDefined();
    expect(screen.getAllByText("暫定").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("已確認").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("digitraffic").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("FIN-HEL-1").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("12.5 秒").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("2026-01-01 00:05:00 UTC").length).toBeGreaterThanOrEqual(2);

    const ellipseSvg = screen.getByRole("img", { name: /不確定橢圓預覽/ });
    expect(ellipseSvg.querySelector("polygon")?.getAttribute("points")).toBeTruthy();
    expect(screen.getByText(/半長軸 120\.0 m/)).toBeDefined();
    expect(screen.getAllByText(/原始分群（不可變）：/)).toHaveLength(2);
    expect(screen.getAllByText("trk-00000000000000c3").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("digitraffic 偵測 (24.10000, 120.10000)")).toBeDefined();

    fireEvent.click(screen.getByRole("checkbox", { name: "包含已關閉航跡" }));
    expect(props.onIncludeClosedChange).toHaveBeenCalledWith(true);
  });

  it("blocks closed tracks from direct status transition and requires actor/reason for status change", async () => {
    const onStatusChange = vi.fn().mockResolvedValue(undefined);
    const props = makeProps({ onStatusChange });
    const { rerender } = render(<TrackWorkbenchSection {...props} />);

    const statusForm = screen.getByRole("form", { name: "航跡狀態轉移" });
    fireEvent.submit(statusForm);
    expect(screen.getByRole("alert").textContent).toContain("請填寫狀態轉移的操作者與原因");
    expect(onStatusChange).not.toHaveBeenCalled();

    fireEvent.change(within(statusForm).getByLabelText("目標狀態"), {
      target: { value: "coasting" },
    });
    fireEvent.change(within(statusForm).getByLabelText("狀態轉移操作者"), {
      target: { value: "operator:duty1" },
    });
    fireEvent.change(within(statusForm).getByLabelText("狀態轉移原因"), {
      target: { value: "AIS 訊號短暫中斷" },
    });
    fireEvent.click(within(statusForm).getByRole("button", { name: "更新狀態" }));

    await waitFor(() => {
      expect(onStatusChange).toHaveBeenCalledWith(TRACK_A.track_id, {
        new_status: "coasting",
        actor: "operator:duty1",
        reason: "AIS 訊號短暫中斷",
      });
    });

    const closedDetail: TrackDetail = {
      ...DETAIL_A,
      track: { ...TRACK_A, status: "closed" },
    };
    rerender(<TrackWorkbenchSection {...props} detail={makeApiData(closedDetail)} />);
    expect(screen.getByText(/此航跡已關閉（終態），禁止直接轉移狀態/)).toBeDefined();
  });

  it("handles merge and split strict-subset validation", async () => {
    const onMergeTracks = vi.fn().mockResolvedValue(undefined);
    const onSplitTrack = vi.fn().mockResolvedValue(undefined);
    render(<TrackWorkbenchSection {...makeProps({ onMergeTracks, onSplitTrack })} />);

    const mergeForm = screen.getByRole("form", { name: "人工合併航跡" });
    fireEvent.change(within(mergeForm).getByLabelText("併入次航跡"), {
      target: { value: TRACK_B.track_id },
    });
    fireEvent.change(within(mergeForm).getByLabelText("合併操作者"), {
      target: { value: "operator:m1" },
    });
    fireEvent.change(within(mergeForm).getByLabelText("合併原因"), {
      target: { value: "同船航跡確認" },
    });
    fireEvent.click(within(mergeForm).getByRole("button", { name: "確認合併" }));
    await waitFor(() => {
      expect(onMergeTracks).toHaveBeenCalledWith({
        primary_track_id: TRACK_A.track_id,
        secondary_track_id: TRACK_B.track_id,
        actor: "operator:m1",
        reason: "同船航跡確認",
      });
    });

    const splitForm = screen.getByRole("form", { name: "人工拆分航跡" });
    const det1 = within(splitForm).getByRole("checkbox", {
      name: "選取偵測 det-0000000000000001",
    });
    const det2 = within(splitForm).getByRole("checkbox", {
      name: "選取偵測 det-0000000000000002",
    });
    fireEvent.click(det1);
    fireEvent.click(det2);
    fireEvent.change(within(splitForm).getByLabelText("拆分操作者"), {
      target: { value: "operator:s1" },
    });
    fireEvent.change(within(splitForm).getByLabelText("拆分原因"), {
      target: { value: "分離異常點" },
    });
    fireEvent.click(within(splitForm).getByRole("button", { name: "確認拆分" }));
    expect(screen.getByRole("alert").textContent).toContain("非空真子集");
    expect(onSplitTrack).not.toHaveBeenCalled();

    fireEvent.click(det1);
    fireEvent.click(within(splitForm).getByRole("button", { name: "確認拆分" }));
    await waitFor(() => {
      expect(onSplitTrack).toHaveBeenCalledWith(TRACK_A.track_id, {
        detection_ids: ["det-0000000000000002"],
        actor: "operator:s1",
        reason: "分離異常點",
      });
    });
  });

  it("reverts lineage event with actor/reason and surfaces 409 conflict alerts", async () => {
    const onRevertLineage = vi
      .fn()
      .mockRejectedValue(
        new ApiError(409, "ontology_conflict", "後續已有較新變更，請先依序復原最新異動"),
      );
    render(<TrackWorkbenchSection {...makeProps({ onRevertLineage })} />);

    fireEvent.click(screen.getByRole("button", { name: "復原" }));
    const revertForm = screen.getByRole("form", { name: "確認復原系譜事件" });
    fireEvent.change(within(revertForm).getByLabelText("復原操作者"), {
      target: { value: "supervisor:s1" },
    });
    fireEvent.change(within(revertForm).getByLabelText("復原原因"), {
      target: { value: "嘗試復原合併" },
    });
    fireEvent.click(within(revertForm).getByRole("button", { name: "確認復原" }));

    const alert = await screen.findByRole("alert");
    expect(onRevertLineage).toHaveBeenCalledWith("lin-0000000000000002", {
      actor: "supervisor:s1",
      reason: "嘗試復原合併",
    });
    expect(alert.textContent).toContain("409 ontology_conflict");
    expect(alert.textContent).toContain("後續已有較新變更");
  });

  it("requires actor/reason for AIS-RF association confirm/reject decisions", async () => {
    const onDecideAssociation = vi.fn().mockResolvedValue(undefined);
    render(<TrackWorkbenchSection {...makeProps({ onDecideAssociation })} />);

    fireEvent.click(screen.getByRole("button", { name: "確認" }));
    expect(screen.getByRole("alert").textContent).toContain("請填寫身分關聯決策的操作者與原因");
    expect(onDecideAssociation).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText(`關聯決策操作者 ${ASSOC_1.association_id}`), {
      target: { value: "operator:analyst" },
    });
    fireEvent.change(screen.getByLabelText(`關聯決策原因 ${ASSOC_1.association_id}`), {
      target: { value: "時空與指紋相符" },
    });
    fireEvent.click(screen.getByRole("button", { name: "確認" }));

    await waitFor(() => {
      expect(onDecideAssociation).toHaveBeenCalledWith(ASSOC_1.association_id, {
        decision: "confirmed",
        actor: "operator:analyst",
        reason: "時空與指紋相符",
      });
    });

    fireEvent.change(screen.getByLabelText(`關聯決策原因 ${ASSOC_1.association_id}`), {
      target: { value: "再確認否定" },
    });
    fireEvent.click(screen.getByRole("button", { name: "否決" }));
    await waitFor(() => {
      expect(onDecideAssociation).toHaveBeenLastCalledWith(ASSOC_1.association_id, {
        decision: "rejected",
        actor: "operator:analyst",
        reason: "再確認否定",
      });
    });
  });
});
