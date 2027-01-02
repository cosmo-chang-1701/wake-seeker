import { useState } from "react";

import { ApiError } from "../../api/client";
import type {
  AssociationDecision,
  AssociationDecisionRequest,
  AssociationStatus,
  ItemList,
  LineageEventKind,
  LineageRevertRequest,
  TimelineEntryKind,
  TrackAssociation,
  TrackDetail,
  TrackMergeRequest,
  TrackSplitRequest,
  TrackStatus,
  TrackStatusRequest,
  TrackSummary,
  TrackTimelineResponse,
} from "../../api/types";
import type { ApiData } from "../../api/useApiData";
import { formatTime } from "../../labels";
import { SourceStatus } from "../system/SourceStatus";
import { ellipseSvgPoints } from "./ellipse";

const TRACK_STATUS_LABELS: Record<TrackStatus, string> = {
  tentative: "暫定",
  confirmed: "已確認",
  coasting: "滑行中",
  closed: "已關閉",
};

const TRACK_STATUS_BADGE_CLASSES: Record<TrackStatus, string> = {
  tentative: "status-badge status-pending",
  confirmed: "status-badge status-confirmed",
  coasting: "status-badge status-monitoring",
  closed: "status-badge status-false_positive",
};

// closed 為終態，僅能透過復原對應系譜事件重新開啟
const ALLOWED_TRACK_TRANSITIONS: Record<TrackStatus, readonly TrackStatus[]> = {
  tentative: ["confirmed", "coasting", "closed"],
  confirmed: ["coasting", "closed"],
  coasting: ["confirmed", "closed"],
  closed: [],
};

const LINEAGE_KIND_LABELS: Record<LineageEventKind, string> = {
  create: "建立",
  status_change: "狀態變更",
  merge: "合併",
  split: "拆分",
  close: "關閉",
  revert: "復原",
  association_decision: "關聯決策",
};

const REVERTIBLE_LINEAGE_KINDS = new Set<LineageEventKind>([
  "status_change",
  "merge",
  "split",
  "close",
]);

const ASSOCIATION_STATUS_LABELS: Record<AssociationStatus, string> = {
  suggested: "建議",
  confirmed: "已確認",
  rejected: "已否決",
};

const ASSOCIATION_STATUS_BADGE_CLASSES: Record<AssociationStatus, string> = {
  suggested: "status-badge status-pending",
  confirmed: "status-badge status-confirmed",
  rejected: "status-badge status-false_positive",
};

const TIMELINE_KIND_LABELS: Record<TimelineEntryKind, string> = {
  detection: "偵測",
  lineage: "系譜",
  association: "關聯",
  event: "事件",
};

const ELLIPSE_VIEW_SIZE = 128;
const ELLIPSE_CENTER = ELLIPSE_VIEW_SIZE / 2;
const ELLIPSE_MAX_RADIUS = 44;

function formatAgeSeconds(ageS: number | null | undefined): string {
  if (ageS === null || ageS === undefined || !Number.isFinite(ageS)) {
    return "無";
  }
  return `${ageS.toFixed(1)} 秒`;
}

function formatOptionalTime(value: string | null | undefined): string {
  if (value === null || value === undefined || value.trim() === "") {
    return "無";
  }
  return formatTime(value);
}

function formatMutationError(error: unknown): string {
  if (error instanceof ApiError) {
    return `操作失敗（HTTP ${error.status} ${error.code}）：${error.message}`;
  }
  if (error instanceof Error) {
    return `操作失敗：${error.message}`;
  }
  return "操作失敗：發生未預期的錯誤。";
}

function isTrackStatus(value: string): value is TrackStatus {
  return Object.hasOwn(TRACK_STATUS_LABELS, value);
}

export interface TrackWorkbenchSectionProps {
  tracks: ApiData<ItemList<TrackSummary>>;
  includeClosed: boolean;
  onIncludeClosedChange: (next: boolean) => void;
  selectedTrackId: string | null;
  onSelectTrack: (trackId: string) => void;
  detail: ApiData<TrackDetail> | null;
  timeline: ApiData<TrackTimelineResponse> | null;
  associations: ApiData<ItemList<TrackAssociation>>;
  onStatusChange: (trackId: string, request: TrackStatusRequest) => Promise<void>;
  onMergeTracks: (request: TrackMergeRequest) => Promise<void>;
  onSplitTrack: (trackId: string, request: TrackSplitRequest) => Promise<void>;
  onRevertLineage: (lineageId: string, request: LineageRevertRequest) => Promise<void>;
  onDecideAssociation: (
    associationId: string,
    request: AssociationDecisionRequest,
  ) => Promise<void>;
  onReload?: () => void;
}

export function TrackWorkbenchSection({
  tracks,
  includeClosed,
  onIncludeClosedChange,
  selectedTrackId,
  onSelectTrack,
  detail,
  timeline,
  associations,
  onStatusChange,
  onMergeTracks,
  onSplitTrack,
  onRevertLineage,
  onDecideAssociation,
  onReload,
}: TrackWorkbenchSectionProps) {
  const [statusTarget, setStatusTarget] = useState<TrackStatus | "">("");
  const [statusActor, setStatusActor] = useState("");
  const [statusReason, setStatusReason] = useState("");

  const [mergeSecondaryId, setMergeSecondaryId] = useState("");
  const [mergeActor, setMergeActor] = useState("");
  const [mergeReason, setMergeReason] = useState("");

  const [selectedDetectionIds, setSelectedDetectionIds] = useState<string[]>([]);
  const [splitActor, setSplitActor] = useState("");
  const [splitReason, setSplitReason] = useState("");

  const [revertTargetId, setRevertTargetId] = useState<string | null>(null);
  const [revertActor, setRevertActor] = useState("");
  const [revertReason, setRevertReason] = useState("");

  const [assocInputs, setAssocInputs] = useState<Record<string, { actor: string; reason: string }>>(
    {},
  );

  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);

  const trackItems = tracks.data?.items ?? [];
  const selectedDetail = detail?.data ?? null;
  const activeTrack = selectedDetail?.track ?? null;
  const detections = selectedDetail?.detections ?? [];
  const lineageEntries = selectedDetail?.lineage ?? [];
  const timelineItems = timeline?.data?.items ?? [];
  const associationItems = associations.data?.items ?? [];

  const revertedLineageIds = new Set(
    lineageEntries
      .filter((item) => item.event_kind === "revert" && item.reverted_lineage_id !== null)
      .map((item) => item.reverted_lineage_id),
  );

  const originalTrackIds = Array.from(
    new Set(
      detections
        .map((det) => det.original_track_id)
        .filter((id): id is string => id !== null && id !== ""),
    ),
  );

  const allowedNextStatuses = activeTrack ? ALLOWED_TRACK_TRANSITIONS[activeTrack.status] : [];
  const effectiveStatusTarget: TrackStatus | "" =
    statusTarget !== "" && allowedNextStatuses.includes(statusTarget)
      ? statusTarget
      : (allowedNextStatuses[0] ?? "");

  const mergeCandidates = trackItems.filter(
    (item) => item.status !== "closed" && item.track_id !== activeTrack?.track_id,
  );

  function clearFeedback() {
    setActionError(null);
    setActionSuccess(null);
  }

  function handleSelectTrack(trackId: string) {
    if (trackId !== selectedTrackId) {
      setSelectedDetectionIds([]);
      setMergeSecondaryId("");
      setStatusTarget("");
      setRevertTargetId(null);
      clearFeedback();
    }
    onSelectTrack(trackId);
  }

  function toggleDetection(detectionId: string) {
    setSelectedDetectionIds((prev) =>
      prev.includes(detectionId)
        ? prev.filter((id) => id !== detectionId)
        : [...prev, detectionId],
    );
  }

  function getAssocInput(associationId: string): { actor: string; reason: string } {
    return assocInputs[associationId] ?? { actor: "", reason: "" };
  }

  function updateAssocInput(
    associationId: string,
    patch: Partial<{ actor: string; reason: string }>,
  ) {
    setAssocInputs((prev) => {
      const current = prev[associationId] ?? { actor: "", reason: "" };
      return { ...prev, [associationId]: { ...current, ...patch } };
    });
  }

  async function runAction(action: () => Promise<void>, successMessage: string): Promise<boolean> {
    setBusy(true);
    clearFeedback();
    try {
      await action();
      setActionSuccess(successMessage);
      return true;
    } catch (error) {
      setActionError(formatMutationError(error));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function handleStatusSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeTrack || effectiveStatusTarget === "") {
      return;
    }
    const actor = statusActor.trim();
    const reason = statusReason.trim();
    if (!actor || !reason) {
      setActionSuccess(null);
      setActionError("請填寫狀態轉移的操作者與原因。");
      return;
    }
    const ok = await runAction(
      () =>
        onStatusChange(activeTrack.track_id, {
          new_status: effectiveStatusTarget,
          actor,
          reason,
        }),
      `已將航跡 ${activeTrack.track_id} 狀態更新為「${TRACK_STATUS_LABELS[effectiveStatusTarget]}」。`,
    );
    if (ok) {
      setStatusReason("");
    }
  }

  async function handleMergeSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeTrack) {
      return;
    }
    const actor = mergeActor.trim();
    const reason = mergeReason.trim();
    if (!mergeSecondaryId) {
      setActionSuccess(null);
      setActionError("請先選擇要併入的次航跡。");
      return;
    }
    if (!actor || !reason) {
      setActionSuccess(null);
      setActionError("請填寫合併的操作者與原因。");
      return;
    }
    const ok = await runAction(
      () =>
        onMergeTracks({
          primary_track_id: activeTrack.track_id,
          secondary_track_id: mergeSecondaryId,
          actor,
          reason,
        }),
      `已將航跡 ${mergeSecondaryId} 合併至 ${activeTrack.track_id}。`,
    );
    if (ok) {
      setMergeSecondaryId("");
      setMergeReason("");
    }
  }

  async function handleSplitSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeTrack) {
      return;
    }
    const actor = splitActor.trim();
    const reason = splitReason.trim();
    // 後端要求非空真子集，避免產生空殼原航跡或無意義拆分
    if (selectedDetectionIds.length === 0 || selectedDetectionIds.length >= detections.length) {
      setActionSuccess(null);
      setActionError("拆分偵測必須為原航跡的非空真子集（至少 1 筆且不可全選）。");
      return;
    }
    if (!actor || !reason) {
      setActionSuccess(null);
      setActionError("請填寫拆分的操作者與原因。");
      return;
    }
    const ok = await runAction(
      () =>
        onSplitTrack(activeTrack.track_id, {
          detection_ids: selectedDetectionIds,
          actor,
          reason,
        }),
      `已從航跡 ${activeTrack.track_id} 拆出 ${selectedDetectionIds.length} 筆偵測。`,
    );
    if (ok) {
      setSelectedDetectionIds([]);
      setSplitReason("");
    }
  }

  async function handleRevertSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!revertTargetId) {
      return;
    }
    const actor = revertActor.trim();
    const reason = revertReason.trim();
    if (!actor || !reason) {
      setActionSuccess(null);
      setActionError("請填寫復原的操作者與原因。");
      return;
    }
    const ok = await runAction(
      () => onRevertLineage(revertTargetId, { actor, reason }),
      `已復原系譜事件 ${revertTargetId}。`,
    );
    if (ok) {
      setRevertTargetId(null);
      setRevertReason("");
    }
  }

  async function handleAssociationDecision(associationId: string, decision: AssociationDecision) {
    const input = getAssocInput(associationId);
    const actor = input.actor.trim();
    const reason = input.reason.trim();
    if (!actor || !reason) {
      setActionSuccess(null);
      setActionError("請填寫身分關聯決策的操作者與原因。");
      return;
    }
    const ok = await runAction(
      () => onDecideAssociation(associationId, { decision, actor, reason }),
      `已完成關聯 ${associationId} 的「${decision === "confirmed" ? "確認" : "否決"}」決策。`,
    );
    if (ok) {
      updateAssocInput(associationId, { reason: "" });
    }
  }

  const ellipse = selectedDetail?.uncertainty_ellipse ?? null;
  const ellipsePoints = ellipse
    ? ellipseSvgPoints(
        ellipse.semi_major_m,
        ellipse.semi_minor_m,
        ellipse.bearing_deg,
        ELLIPSE_CENTER,
        ELLIPSE_CENTER,
        ELLIPSE_MAX_RADIUS,
      )
    : "";

  return (
    <section className="space-y-4" aria-labelledby="tracks-workbench-heading">
      <div className="page-header">
        <div className="min-w-0">
          <h2 id="tracks-workbench-heading" className="page-title">
            航跡本體工作台
          </h2>
          <p className="page-subtitle">
            狀態變更、合併、拆分、復原與關聯決策皆須填入操作者與原因，並寫入不可變系譜紀錄。
          </p>
        </div>
        {onReload !== undefined && (
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="btn" onClick={onReload}>
              重新載入
            </button>
          </div>
        )}
      </div>

      {actionError !== null && (
        <div role="alert" className="feedback-banner feedback-error">
          {actionError}
        </div>
      )}
      {actionSuccess !== null && (
        <output className="feedback-banner feedback-success block">
          {actionSuccess}
        </output>
      )}

      {/* 航跡清單 */}
      <section className="surface-panel space-y-3 px-5 py-4" aria-labelledby="tracks-list-heading">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h3 id="tracks-list-heading" className="m-0 text-base font-bold text-ink">
            航跡清單
          </h3>
          <label className="inline-flex cursor-pointer items-center gap-2 text-sm text-ink">
            <input
              type="checkbox"
              checked={includeClosed}
              onChange={(event) => onIncludeClosedChange(event.target.checked)}
            />
            包含已關閉航跡
          </label>
        </div>

        <SourceStatus label="航跡清單" source={tracks} />

        {tracks.data !== null && trackItems.length === 0 && (
          <p className="empty-note">目前尚無航跡資料，請先完成批次同步後再檢視。</p>
        )}

        {trackItems.length > 0 && (
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">航跡編號</th>
                  <th scope="col">狀態</th>
                  <th scope="col">船舶 MMSI / 發射源</th>
                  <th scope="col" className="num-col">
                    偵測數
                  </th>
                  <th scope="col">來源</th>
                  <th scope="col">測站</th>
                  <th scope="col">定位時間</th>
                  <th scope="col" className="num-col">
                    資料年齡
                  </th>
                </tr>
              </thead>
              <tbody>
                {trackItems.map((track) => {
                  const selected = track.track_id === selectedTrackId;
                  return (
                    <tr key={track.track_id} aria-current={selected ? "true" : undefined}>
                      <th scope="row" className="whitespace-nowrap">
                        <button
                          type="button"
                          className="cursor-pointer border-0 bg-transparent p-0 text-left font-mono text-sm font-semibold text-channel underline-offset-2 hover:underline"
                          onClick={() => handleSelectTrack(track.track_id)}
                        >
                          {track.track_id}
                        </button>
                      </th>
                      <td className="whitespace-nowrap">
                        <span className={TRACK_STATUS_BADGE_CLASSES[track.status]}>
                          {TRACK_STATUS_LABELS[track.status]}
                        </span>
                      </td>
                      <td className="font-mono text-xs">
                        <div>
                          MMSI：{track.vessel_mmsi ?? <span className="muted-value font-sans">無</span>}
                        </div>
                        <div>
                          發射源：{track.emitter_id ?? <span className="muted-value font-sans">無</span>}
                        </div>
                      </td>
                      <td className="num-col">{track.detection_count}</td>
                      <td>
                        <code>{track.last_source}</code>
                      </td>
                      <td>{track.last_station ?? <span className="muted-value">無</span>}</td>
                      <td className="whitespace-nowrap text-[0.8125rem] text-ink-muted">
                        {formatTime(track.last_position_at)}
                      </td>
                      <td className="num-col">{formatAgeSeconds(track.last_age_s)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 選取航跡明細、橢圓預覽與人工操作 */}
      {selectedTrackId !== null && (
        <section
          className="surface-panel space-y-5 px-5 py-4"
          aria-labelledby="track-detail-heading"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 id="track-detail-heading" className="m-0 text-base font-bold text-ink">
              航跡明細：<code>{selectedTrackId}</code>
            </h3>
            {activeTrack !== null && (
              <div className="flex flex-wrap items-center gap-2">
                <span className={TRACK_STATUS_BADGE_CLASSES[activeTrack.status]}>
                  {TRACK_STATUS_LABELS[activeTrack.status]}
                </span>
                {originalTrackIds.map((origId) => (
                  <span key={origId} className="status-badge">
                    原始分群（不可變）：<code>{origId}</code>
                  </span>
                ))}
              </div>
            )}
          </div>

          {detail !== null && <SourceStatus label="航跡明細" source={detail} />}

          {activeTrack !== null && ellipse !== null && (
            <>
              <div className="grid gap-4 md:grid-cols-[max-content_minmax(0,1fr)]">
                {/* 不確定性橢圓 SVG 預覽 */}
                <figure className="m-0 flex flex-col items-center gap-1.5 rounded-[var(--radius-control)] border border-rule bg-hull-wash p-3">
                  <svg
                    role="img"
                    aria-label={`不確定橢圓預覽：半長軸 ${ellipse.semi_major_m.toFixed(1)} 公尺，半短軸 ${ellipse.semi_minor_m.toFixed(1)} 公尺，方位角 ${ellipse.bearing_deg.toFixed(1)} 度`}
                    width={ELLIPSE_VIEW_SIZE}
                    height={ELLIPSE_VIEW_SIZE}
                    viewBox={`0 0 ${ELLIPSE_VIEW_SIZE} ${ELLIPSE_VIEW_SIZE}`}
                    className="block rounded-[var(--radius-control)] border border-rule bg-hull"
                  >
                    <line
                      x1={ELLIPSE_CENTER}
                      y1={8}
                      x2={ELLIPSE_CENTER}
                      y2={ELLIPSE_VIEW_SIZE - 8}
                      stroke="#cbd5e1"
                      strokeWidth={1}
                      strokeDasharray="3 3"
                    />
                    <line
                      x1={8}
                      y1={ELLIPSE_CENTER}
                      x2={ELLIPSE_VIEW_SIZE - 8}
                      y2={ELLIPSE_CENTER}
                      stroke="#cbd5e1"
                      strokeWidth={1}
                      strokeDasharray="3 3"
                    />
                    <text
                      x={ELLIPSE_CENTER}
                      y={12}
                      textAnchor="middle"
                      fontSize="9"
                      fill="#4c6070"
                    >
                      N
                    </text>
                    <polygon
                      points={ellipsePoints}
                      fill="rgba(12, 94, 140, 0.22)"
                      stroke="#0c5e8c"
                      strokeWidth={2}
                    />
                    <circle cx={ELLIPSE_CENTER} cy={ELLIPSE_CENTER} r={2.5} fill="#0c5e8c" />
                  </svg>
                  <figcaption className="text-center text-xs text-ink-muted tabular-nums">
                    半長軸 {ellipse.semi_major_m.toFixed(1)} m｜半短軸{" "}
                    {ellipse.semi_minor_m.toFixed(1)} m｜方位角 {ellipse.bearing_deg.toFixed(1)}°
                  </figcaption>
                </figure>

                <dl className="dossier-facts">
                  <dt>最新來源</dt>
                  <dd>
                    <code>{activeTrack.last_source}</code>
                  </dd>
                  <dt>最新測站</dt>
                  <dd>{activeTrack.last_station ?? "無"}</dd>
                  <dt>定位時間</dt>
                  <dd>{formatTime(activeTrack.last_position_at)}</dd>
                  <dt>定位年齡</dt>
                  <dd>{formatAgeSeconds(activeTrack.last_age_s)}</dd>
                  <dt>船舶 MMSI</dt>
                  <dd>{activeTrack.vessel_mmsi ?? "無"}</dd>
                  <dt>發射源編號</dt>
                  <dd>{activeTrack.emitter_id ?? "無"}</dd>
                  <dt>信心度</dt>
                  <dd>{activeTrack.confidence.toFixed(2)}</dd>
                  <dt>已併入航跡</dt>
                  <dd>{activeTrack.merged_into_track_id ?? "無"}</dd>
                </dl>
              </div>

              {/* 狀態轉移與合併表單 */}
              <div className="grid gap-4 lg:grid-cols-2">
                <form
                  className="space-y-2.5 rounded-[var(--radius-control)] border border-rule-subtle bg-hull-wash p-3.5"
                  onSubmit={handleStatusSubmit}
                  aria-label="航跡狀態轉移"
                >
                  <h4 className="m-0 text-sm font-bold text-ink">人工狀態轉移</h4>
                  {activeTrack.status === "closed" ? (
                    <p className="m-0 text-sm text-ink-muted">
                      此航跡已關閉（終態），禁止直接轉移狀態；若需重新開啟，請於下方系譜帳本復原對應事件。
                    </p>
                  ) : (
                    <>
                      <div className="grid gap-2 sm:grid-cols-3">
                        <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                          目標狀態
                          <select
                            className="field-control"
                            value={effectiveStatusTarget}
                            onChange={(event) => {
                              if (isTrackStatus(event.target.value)) {
                                setStatusTarget(event.target.value);
                              }
                            }}
                          >
                            {allowedNextStatuses.map((status) => (
                              <option key={status} value={status}>
                                {TRACK_STATUS_LABELS[status]}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                          狀態轉移操作者
                          <input
                            className="field-control"
                            type="text"
                            placeholder="例如 operator:duty1"
                            value={statusActor}
                            onChange={(event) => setStatusActor(event.target.value)}
                          />
                        </label>
                        <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                          狀態轉移原因
                          <input
                            className="field-control"
                            type="text"
                            placeholder="請填寫確認依據"
                            value={statusReason}
                            onChange={(event) => setStatusReason(event.target.value)}
                          />
                        </label>
                      </div>
                      <button type="submit" className="btn btn-primary" disabled={busy}>
                        更新狀態
                      </button>
                    </>
                  )}
                </form>

                <form
                  className="space-y-2.5 rounded-[var(--radius-control)] border border-rule-subtle bg-hull-wash p-3.5"
                  onSubmit={handleMergeSubmit}
                  aria-label="人工合併航跡"
                >
                  <h4 className="m-0 text-sm font-bold text-ink">人工合併航跡</h4>
                  {activeTrack.status === "closed" ? (
                    <p className="m-0 text-sm text-ink-muted">已關閉航跡無法作為合併主航跡。</p>
                  ) : (
                    <>
                      <div className="grid gap-2 sm:grid-cols-3">
                        <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                          併入次航跡
                          <select
                            className="field-control"
                            value={mergeSecondaryId}
                            onChange={(event) => setMergeSecondaryId(event.target.value)}
                          >
                            <option value="">請選擇次航跡</option>
                            {mergeCandidates.map((candidate) => (
                              <option key={candidate.track_id} value={candidate.track_id}>
                                {candidate.track_id}（{TRACK_STATUS_LABELS[candidate.status]}）
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                          合併操作者
                          <input
                            className="field-control"
                            type="text"
                            placeholder="例如 operator:duty1"
                            value={mergeActor}
                            onChange={(event) => setMergeActor(event.target.value)}
                          />
                        </label>
                        <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                          合併原因
                          <input
                            className="field-control"
                            type="text"
                            placeholder="請填寫合併依據"
                            value={mergeReason}
                            onChange={(event) => setMergeReason(event.target.value)}
                          />
                        </label>
                      </div>
                      <button type="submit" className="btn" disabled={busy}>
                        確認合併
                      </button>
                    </>
                  )}
                </form>
              </div>

              {/* 人工拆分航跡與偵測清單 */}
              <form
                className="space-y-3 border-t border-rule-subtle pt-4"
                onSubmit={handleSplitSubmit}
                aria-label="人工拆分航跡"
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h4 className="m-0 text-sm font-bold text-ink">
                    偵測紀錄與人工拆分（已選 {selectedDetectionIds.length} / {detections.length}）
                  </h4>
                  <span className="text-xs text-ink-muted">
                    original_track_id 永久保留原始分群，拆分僅更新 current_track_id。
                  </span>
                </div>
                {detections.length === 0 ? (
                  <p className="empty-note">目前此航跡無隸屬偵測紀錄。</p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th scope="col">選取</th>
                          <th scope="col">偵測編號</th>
                          <th scope="col">原始分群</th>
                          <th scope="col">來源</th>
                          <th scope="col">測站</th>
                          <th scope="col">定位時間</th>
                          <th scope="col" className="num-col">
                            資料年齡
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {detections.map((det) => (
                          <tr key={det.detection_id}>
                            <td>
                              <input
                                type="checkbox"
                                aria-label={`選取偵測 ${det.detection_id}`}
                                checked={selectedDetectionIds.includes(det.detection_id)}
                                disabled={activeTrack.status === "closed"}
                                onChange={() => toggleDetection(det.detection_id)}
                              />
                            </td>
                            <td className="whitespace-nowrap">
                              <code>{det.detection_id}</code>
                            </td>
                            <td className="whitespace-nowrap">
                              <code>{det.original_track_id ?? "無"}</code>
                            </td>
                            <td>
                              <code>{det.source}</code>
                            </td>
                            <td>{det.station ?? <span className="muted-value">無</span>}</td>
                            <td className="whitespace-nowrap text-[0.8125rem] text-ink-muted">
                              {formatTime(det.position_at)}
                            </td>
                            <td className="num-col">{formatAgeSeconds(det.age_s)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {activeTrack.status !== "closed" && detections.length > 1 && (
                  <div className="flex flex-wrap items-end gap-2">
                    <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                      拆分操作者
                      <input
                        className="field-control"
                        type="text"
                        placeholder="例如 operator:duty1"
                        value={splitActor}
                        onChange={(event) => setSplitActor(event.target.value)}
                      />
                    </label>
                    <label className="flex flex-col gap-1 text-xs font-medium text-ink-muted">
                      拆分原因
                      <input
                        className="field-control"
                        type="text"
                        placeholder="請填寫拆分依據"
                        value={splitReason}
                        onChange={(event) => setSplitReason(event.target.value)}
                      />
                    </label>
                    <button type="submit" className="btn" disabled={busy}>
                      確認拆分
                    </button>
                  </div>
                )}
              </form>

              {/* 不可變系譜帳本 */}
              <div className="space-y-2.5 border-t border-rule-subtle pt-4">
                <h4 className="m-0 text-sm font-bold text-ink">不可變系譜帳本</h4>
                {lineageEntries.length === 0 ? (
                  <p className="empty-note">尚無系譜紀錄。</p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th scope="col">系譜編號</th>
                          <th scope="col">類型</th>
                          <th scope="col">操作者</th>
                          <th scope="col">原因</th>
                          <th scope="col">時間</th>
                          <th scope="col">操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {lineageEntries.map((entry) => {
                          const canRevert =
                            REVERTIBLE_LINEAGE_KINDS.has(entry.event_kind) &&
                            !revertedLineageIds.has(entry.lineage_id);
                          return (
                            <tr key={entry.lineage_id}>
                              <td>
                                <code>{entry.lineage_id}</code>
                              </td>
                              <td>{LINEAGE_KIND_LABELS[entry.event_kind]}</td>
                              <td>{entry.actor}</td>
                              <td>{entry.reason}</td>
                              <td>{formatTime(entry.created_at)}</td>
                              <td>
                                {revertedLineageIds.has(entry.lineage_id) ? (
                                  <span className="status-badge">已復原</span>
                                ) : canRevert ? (
                                  <button
                                    type="button"
                                    className="btn btn-sm"
                                    disabled={busy}
                                    onClick={() => {
                                      clearFeedback();
                                      setRevertTargetId(entry.lineage_id);
                                    }}
                                  >
                                    復原
                                  </button>
                                ) : (
                                  <span className="text-xs text-ink-muted">不可復原</span>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}

                {revertTargetId !== null && (
                  <form
                    className="flex flex-wrap items-end gap-2 rounded-[var(--radius-control)] border border-warning-border bg-warning-bg p-3"
                    onSubmit={handleRevertSubmit}
                    aria-label="確認復原系譜事件"
                  >
                    <p className="m-0 w-full text-xs font-semibold text-warning-ink">
                      即將復原系譜事件：<code>{revertTargetId}</code>
                    </p>
                    <label className="flex flex-col gap-1 text-xs font-medium text-ink">
                      復原操作者
                      <input
                        className="field-control"
                        type="text"
                        placeholder="例如 supervisor:s1"
                        value={revertActor}
                        onChange={(event) => setRevertActor(event.target.value)}
                      />
                    </label>
                    <label className="flex flex-col gap-1 text-xs font-medium text-ink">
                      復原原因
                      <input
                        className="field-control"
                        type="text"
                        placeholder="請填寫復原原因"
                        value={revertReason}
                        onChange={(event) => setRevertReason(event.target.value)}
                      />
                    </label>
                    <button type="submit" className="btn btn-primary" disabled={busy}>
                      確認復原
                    </button>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => setRevertTargetId(null)}
                    >
                      取消
                    </button>
                  </form>
                )}
              </div>

              {/* 證據時間軸 */}
              <div className="space-y-2.5 border-t border-rule-subtle pt-4">
                <h4 className="m-0 text-sm font-bold text-ink">證據時間軸</h4>
                {timeline !== null && <SourceStatus label="證據時間軸" source={timeline} />}
                {timeline?.data !== null && timeline !== null && timelineItems.length === 0 && (
                  <p className="empty-note">尚無時間軸紀錄。</p>
                )}
                {timelineItems.length > 0 && (
                  <div className="overflow-x-auto">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th scope="col">時間（UTC）</th>
                          <th scope="col">類型</th>
                          <th scope="col">來源</th>
                          <th scope="col">測站</th>
                          <th scope="col">定位時間</th>
                          <th scope="col" className="num-col">
                            資料年齡
                          </th>
                          <th scope="col">摘要</th>
                        </tr>
                      </thead>
                      <tbody>
                        {timelineItems.map((item) => (
                          <tr key={`${item.entry_kind}-${item.reference_id}-${item.timestamp}`}>
                            <td className="whitespace-nowrap text-[0.8125rem] text-ink-muted">
                              {formatTime(item.timestamp)}
                            </td>
                            <td className="whitespace-nowrap">
                              <span className="status-badge">
                                {TIMELINE_KIND_LABELS[item.entry_kind]}
                              </span>
                            </td>
                            <td>
                              {item.source !== null ? (
                                <code>{item.source}</code>
                              ) : (
                                <span className="muted-value">無</span>
                              )}
                            </td>
                            <td>{item.station ?? <span className="muted-value">無</span>}</td>
                            <td className="whitespace-nowrap text-[0.8125rem] text-ink-muted">
                              {formatOptionalTime(item.position_at)}
                            </td>
                            <td className="num-col">{formatAgeSeconds(item.age_s)}</td>
                            <td>
                              {item.summary}
                              {item.actor !== null && (
                                <span className="ml-1.5 text-xs text-ink-muted">
                                  （操作者：{item.actor}）
                                </span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          )}
        </section>
      )}

      {/* AIS↔RF 身分關聯建議 */}
      <section
        className="surface-panel space-y-3 px-5 py-4"
        aria-labelledby="associations-heading"
      >
        <h3 id="associations-heading" className="m-0 text-base font-bold text-ink">
          AIS↔RF 身分關聯建議
        </h3>
        <SourceStatus label="身分關聯建議" source={associations} />
        {associations.data !== null && associationItems.length === 0 && (
          <p className="empty-note">目前沒有待處理或歷史的 AIS↔RF 身分關聯建議。</p>
        )}
        {associationItems.length > 0 && (
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">關聯編號</th>
                  <th scope="col">航跡 / MMSI / 發射源</th>
                  <th scope="col">狀態</th>
                  <th scope="col">佐證來源（A 階段）</th>
                  <th scope="col">信心度 / 原因</th>
                  <th scope="col">人工決策</th>
                </tr>
              </thead>
              <tbody>
                {associationItems.map((assoc) => {
                  const input = getAssocInput(assoc.association_id);
                  return (
                    <tr key={assoc.association_id}>
                      <td>
                        <code>{assoc.association_id}</code>
                      </td>
                      <td className="font-mono text-xs">
                        <div>{assoc.track_id}</div>
                        <div>MMSI：{assoc.vessel_mmsi ?? "無"}</div>
                        <div>發射源：{assoc.emitter_id ?? "無"}</div>
                      </td>
                      <td>
                        <span className={ASSOCIATION_STATUS_BADGE_CLASSES[assoc.status]}>
                          {ASSOCIATION_STATUS_LABELS[assoc.status]}
                        </span>
                      </td>
                      <td className="text-xs">
                        <div>
                          來源：{assoc.evidence.source ?? "無"}｜測站：
                          {assoc.evidence.station ?? "無"}
                        </div>
                        <div>定位時間：{formatOptionalTime(assoc.evidence.position_at)}</div>
                        <div>年齡：{formatAgeSeconds(assoc.evidence.age_s)}</div>
                      </td>
                      <td className="text-xs">
                        <div>信心度：{assoc.confidence.toFixed(2)}</div>
                        <div>{assoc.reason}</div>
                        {assoc.decided_by !== null && (
                          <div className="mt-1 text-ink-muted">
                            決策：{assoc.decided_by}（{assoc.decision_reason ?? "無"}）
                          </div>
                        )}
                      </td>
                      <td>
                        {assoc.status === "suggested" ? (
                          <div className="flex flex-col gap-1.5">
                            <input
                              className="field-control text-xs"
                              type="text"
                              aria-label={`關聯決策操作者 ${assoc.association_id}`}
                              placeholder="操作者"
                              value={input.actor}
                              onChange={(event) =>
                                updateAssocInput(assoc.association_id, {
                                  actor: event.target.value,
                                })
                              }
                            />
                            <input
                              className="field-control text-xs"
                              type="text"
                              aria-label={`關聯決策原因 ${assoc.association_id}`}
                              placeholder="決策原因"
                              value={input.reason}
                              onChange={(event) =>
                                updateAssocInput(assoc.association_id, {
                                  reason: event.target.value,
                                })
                              }
                            />
                            <div className="flex gap-1.5">
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                disabled={busy}
                                onClick={() =>
                                  void handleAssociationDecision(assoc.association_id, "confirmed")
                                }
                              >
                                確認
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm"
                                disabled={busy}
                                onClick={() =>
                                  void handleAssociationDecision(assoc.association_id, "rejected")
                                }
                              >
                                否決
                              </button>
                            </div>
                          </div>
                        ) : (
                          <span className="text-xs text-ink-muted">已結案</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </section>
  );
}
