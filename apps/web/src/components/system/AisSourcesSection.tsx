import type {
  AisAuditResponse,
  AisCoverageResponse,
  AisCoverageType,
  AisMode,
  AisSourceCatalogItem,
  AisSourcesStatusResponse,
  RbacRole,
} from "../../api/types";
import type { ApiData } from "../../api/useApiData";
import { EVENT_TYPE_LABELS, formatTime } from "../../labels";
import { SourceStatus } from "./SourceStatus";

const MODE_AUDIT_ACTION_LABELS: Record<"mode_changed" | "permission_denied", string> = {
  mode_changed: "模式切換",
  permission_denied: "權限拒絕",
};

const RBAC_ROLE_LABELS: Record<RbacRole, string> = {
  viewer: "檢視者（viewer）",
  operator: "操作員（operator）",
  approver: "核准員（approver）",
  admin: "管理員（admin）",
};

const RBAC_ROLE_VALUES: readonly RbacRole[] = ["viewer", "operator", "approver", "admin"];

function isRbacRoleValue(value: string): value is RbacRole {
  return RBAC_ROLE_VALUES.includes(value as RbacRole);
}

function modeLabel(mode: AisMode | null): string {
  if (mode === null) {
    return "無";
  }
  return mode === "synthetic" ? "合成資料" : "真實模式";
}

const CC_BY_4_URL = "https://creativecommons.org/licenses/by/4.0/";
const CELL_SIZE_PX = 14;
const UNCOVERED_FILL = "transparent";
const UNCOVERED_STROKE = "#dfe7ec";
const COVERED_FALLBACK_FILL = "#4c6070";

const COVERAGE_TYPE_LABELS: Record<AisCoverageType, string> = {
  official_live: "官方即時",
  volunteer_live: "志工即時",
  historical: "歷史資料",
  density: "密度圖層",
  synthetic: "合成資料",
};

const COVERAGE_TYPE_COLORS: Record<AisCoverageType, string> = {
  official_live: "#0c5e8c",
  volunteer_live: "#009e73",
  historical: "#cc79a7",
  density: "#b5842a",
  synthetic: "#d55e00",
};

const LEGEND_COVERAGE_TYPES: readonly AisCoverageType[] = [
  "official_live",
  "volunteer_live",
  "historical",
  "density",
];

function sourceStatusLabel(source: AisSourceCatalogItem): string {
  if (!source.implemented) {
    return "未實作（僅文件）";
  }
  if (!source.configured) {
    return "未設定憑證";
  }
  return "已啟用";
}

function sourceStatusClass(source: AisSourceCatalogItem): string {
  if (!source.implemented) {
    return "status-badge status-false_positive";
  }
  if (!source.configured) {
    return "status-badge status-pending";
  }
  return "status-badge status-confirmed";
}

function renderAttribution(source: AisSourceCatalogItem) {
  if (source.source_name === "digitraffic") {
    return (
      <span>
        Fintraffic / digitraffic.fi，
        <a href={CC_BY_4_URL} target="_blank" rel="noopener noreferrer">
          CC BY 4.0
        </a>
        （已正規化）
        <span className="mt-0.5 block text-xs text-ink-muted">{source.attribution}</span>
      </span>
    );
  }
  // Open Waters 與 BarentsWatch 等來源須以純文字原樣保留歸屬聲明
  return <span>{source.attribution}</span>;
}

function CoverageGrid({ coverage }: { coverage: AisCoverageResponse }) {
  const stepDeg = Number.isFinite(coverage.step_deg) && coverage.step_deg > 0 ? coverage.step_deg : 10;
  const cols = Math.round(360 / stepDeg);
  const rows = Math.round(180 / stepDeg);
  const width = cols * CELL_SIZE_PX;
  const height = rows * CELL_SIZE_PX;
  const equatorY = height / 2;
  const primeMeridianX = width / 2;
  const placedCells = coverage.cells
    .map((cell) => ({
      cell,
      col: Math.round((cell.min_lon + 180) / stepDeg),
      row: Math.round((90 - cell.max_lat) / stepDeg),
    }))
    .sort((a, b) => a.row - b.row || a.col - b.col);
  // 先繪製無覆蓋格再繪製有覆蓋格，確保無覆蓋框線不會蓋住有覆蓋格邊界
  const orderedCells = [
    ...placedCells.filter((item) => !item.cell.has_coverage),
    ...placedCells.filter((item) => item.cell.has_coverage),
  ];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-[var(--radius-control)] border border-rule-subtle bg-hull-wash px-3.5 py-2 text-sm tabular-nums">
        <p className="m-0 text-ink-muted">
          網格解析度：{stepDeg}° × {stepDeg}°｜總格數：{coverage.total_cells}｜有覆蓋格：
          {coverage.covered_cells}｜無覆蓋格：{coverage.uncovered_cells}
        </p>
      </div>
      <div className="overflow-x-auto">
        <svg
          role="img"
          aria-label={`全球 ${stepDeg}° × ${stepDeg}° AIS 覆蓋網格：共 ${coverage.total_cells} 格，有覆蓋 ${coverage.covered_cells} 格，無覆蓋 ${coverage.uncovered_cells} 格`}
          viewBox={`0 0 ${width} ${height}`}
          className="block h-auto w-full max-w-[720px] rounded-[var(--radius-control)] border border-rule bg-hull"
        >
          {orderedCells.map(({ cell, col, row }) => {
            const x = col * CELL_SIZE_PX;
            const y = row * CELL_SIZE_PX;
            const isCovered = cell.has_coverage;
            const sourceType = isCovered ? cell.best_source_type : null;
            const fill = isCovered
              ? sourceType !== null
                ? COVERAGE_TYPE_COLORS[sourceType]
                : COVERED_FALLBACK_FILL
              : UNCOVERED_FILL;
            const label = isCovered
              ? `${cell.cell_id}：${sourceType !== null ? COVERAGE_TYPE_LABELS[sourceType] : "有覆蓋"}（${cell.candidate_sources.join("、")}）`
              : `${cell.cell_id}：無覆蓋（未提供即時資料）`;
            return (
              <rect
                key={cell.cell_id}
                x={x}
                y={y}
                width={CELL_SIZE_PX}
                height={CELL_SIZE_PX}
                fill={fill}
                stroke={isCovered ? "#ffffff" : UNCOVERED_STROKE}
                strokeWidth={0.5}
                data-cell-id={cell.cell_id}
                data-covered={isCovered ? "true" : "false"}
                data-source-type={sourceType ?? "none"}
              >
                <title>{label}</title>
              </rect>
            );
          })}
          {/* 赤道與本初子午線參考線，方便對照 10°×10° 全球座標 */}
          <line
            x1={0}
            y1={equatorY}
            x2={width}
            y2={equatorY}
            stroke="#9db0bd"
            strokeWidth={0.75}
            strokeDasharray="3 3"
          />
          <line
            x1={primeMeridianX}
            y1={0}
            x2={primeMeridianX}
            y2={height}
            stroke="#9db0bd"
            strokeWidth={0.75}
            strokeDasharray="3 3"
          />
        </svg>
      </div>
      <ul
        className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1.5 p-0 text-xs text-ink-muted"
        aria-label="覆蓋網格圖例"
      >
        {LEGEND_COVERAGE_TYPES.map((type) => (
          <li key={type} className="inline-flex items-center gap-1.5 whitespace-nowrap">
            <span
              className="inline-block h-3 w-3 shrink-0 rounded-[2px] border border-rule"
              style={{ backgroundColor: COVERAGE_TYPE_COLORS[type] }}
              aria-hidden="true"
            />
            {COVERAGE_TYPE_LABELS[type]}
          </li>
        ))}
        <li className="inline-flex items-center gap-1.5 whitespace-nowrap">
          <span
            className="inline-block h-3 w-3 shrink-0 rounded-[2px] border border-rule bg-transparent"
            aria-hidden="true"
          />
          無覆蓋格（未提供即時資料，不繪製為有資料）
        </li>
      </ul>
    </div>
  );
}

interface AisSourcesSectionProps {
  aisStatus: ApiData<AisSourcesStatusResponse>;
  aisCoverage: ApiData<AisCoverageResponse>;
  aisAudit: ApiData<AisAuditResponse>;
  actorRole?: RbacRole;
  onActorRoleChange?: (role: RbacRole) => void;
  switchingMode?: boolean;
  switchModeError?: string | null;
  onSwitchMode?: (nextMode: AisMode) => void;
}

export function AisSourcesSection({
  aisStatus,
  aisCoverage,
  aisAudit,
  actorRole,
  onActorRoleChange,
  switchingMode = false,
  switchModeError = null,
  onSwitchMode,
}: AisSourcesSectionProps) {
  const status = aisStatus.data;
  const coverage = aisCoverage.data;
  const audit = aisAudit.data;
  const modeAudit = audit?.mode_audit ?? [];

  return (
    <section className="surface-panel space-y-4 px-5 py-4" aria-labelledby="system-ais-sources">
      <h3 id="system-ais-sources" className="m-0 text-base font-bold text-ink">
        AIS 資料來源與覆蓋
      </h3>

      <div className="space-y-3">
        <SourceStatus label="AIS 來源狀態" source={aisStatus} />
        {status !== null && (
          <>
            <dl className="dossier-facts">
              <dt>資料模式</dt>
              <dd className="flex flex-wrap items-center gap-2">
                <span
                  className={
                    status.mode === "synthetic"
                      ? "status-badge status-synthetic"
                      : "status-badge status-confirmed"
                  }
                >
                  {status.mode === "synthetic"
                    ? "合成資料（不代表真實船舶）"
                    : "真實模式（無 ground truth 對帳）"}
                </span>
                {onSwitchMode !== undefined && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    aria-pressed={status.mode === "live"}
                    disabled={switchingMode}
                    onClick={() =>
                      onSwitchMode(status.mode === "synthetic" ? "live" : "synthetic")
                    }
                  >
                    {switchingMode
                      ? "切換中…"
                      : status.mode === "synthetic"
                        ? "切換至真實模式"
                        : "切換至合成模式"}
                  </button>
                )}
                {actorRole !== undefined && onActorRoleChange !== undefined && (
                  <label className="inline-flex items-center gap-1.5 text-xs text-ink-muted">
                    <span>切換權限角色</span>
                    <select
                      aria-label="AIS 模式切換權限角色"
                      className="field-control py-1 text-xs font-medium text-ink"
                      value={actorRole}
                      onChange={(event) => {
                        if (isRbacRoleValue(event.target.value)) {
                          onActorRoleChange(event.target.value);
                        }
                      }}
                    >
                      {RBAC_ROLE_VALUES.map((value) => (
                        <option key={value} value={value}>
                          {RBAC_ROLE_LABELS[value]}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
              </dd>
              <dt>關注海域</dt>
              <dd>
                {status.region_label}（<code>{status.region_id}</code>）
              </dd>
              <dt>來源整合</dt>
              <dd>{status.merge_mode ? "合併模式" : "單一來源"}</dd>
              <dt>RF 偵測狀態</dt>
              <dd>{status.rf_available ? "可用" : "不可用"}</dd>
              {!status.rf_available && (
                <>
                  <dt>暫不可用事件類型</dt>
                  <dd>
                    {status.unavailable_event_types.length === 0 ? (
                      "無"
                    ) : (
                      <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
                        {status.unavailable_event_types.map((eventType) => (
                          <li key={eventType} className="status-badge status-pending">
                            {EVENT_TYPE_LABELS[eventType]}（{eventType}）
                          </li>
                        ))}
                      </ul>
                    )}
                  </dd>
                </>
              )}
            </dl>

            {switchModeError !== null && switchModeError.trim() !== "" && (
              <div
                role="alert"
                className="rounded-[var(--radius-control)] border border-l-4 border-danger-border bg-danger-bg px-3.5 py-2.5 text-sm text-danger-ink"
              >
                無法切換資料模式：{switchModeError}
              </div>
            )}

            {status.unavailable_notice !== null && status.unavailable_notice.trim() !== "" && (
              <output className="block rounded-[var(--radius-control)] border border-l-4 border-warning-border bg-warning-bg px-3.5 py-2.5 text-sm text-warning-ink">
                {status.unavailable_notice}
              </output>
            )}

            <div className="space-y-1.5">
              <h4 className="m-0 text-sm font-bold text-ink">來源目錄與授權</h4>
              {status.sources.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">目前沒有已登錄的 AIS 來源。</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th scope="col">來源</th>
                        <th scope="col">覆蓋類型</th>
                        <th scope="col">狀態</th>
                        <th scope="col">授權</th>
                        <th scope="col">歸屬聲明</th>
                        <th scope="col">限制說明</th>
                      </tr>
                    </thead>
                    <tbody>
                      {status.sources.map((source) => (
                        <tr key={source.source_name}>
                          <th scope="row" className="whitespace-nowrap">
                            {source.source_name}
                          </th>
                          <td className="whitespace-nowrap">
                            {COVERAGE_TYPE_LABELS[source.coverage_type]}
                          </td>
                          <td>
                            <span className={sourceStatusClass(source)}>
                              {sourceStatusLabel(source)}
                            </span>
                          </td>
                          <td>{source.license_name}</td>
                          <td>{renderAttribution(source)}</td>
                          <td>{source.limitations}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </>
        )}
      </div>

      <div className="space-y-2 border-t border-rule-subtle pt-3">
        <h4 className="m-0 text-sm font-bold text-ink">全球覆蓋網格</h4>
        <SourceStatus label="全球覆蓋網格" source={aisCoverage} />
        {coverage !== null && <CoverageGrid coverage={coverage} />}
      </div>

      <div className="space-y-2 border-t border-rule-subtle pt-3">
        <h4 className="m-0 text-sm font-bold text-ink">來源切換稽核紀錄</h4>
        <SourceStatus label="來源切換稽核" source={aisAudit} />
        {audit !== null && audit.items.length === 0 && (
          <p className="m-0 text-sm text-ink-muted">目前尚無來源切換紀錄。</p>
        )}
        {audit !== null && audit.items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">切換時間</th>
                  <th scope="col">區域</th>
                  <th scope="col">來源變更</th>
                  <th scope="col">原因</th>
                  <th scope="col">連續恢復次數</th>
                </tr>
              </thead>
              <tbody>
                {audit.items.map((item, index) => (
                  <tr key={`${item.timestamp}-${item.region_key}-${index}`}>
                    <td>{formatTime(item.timestamp)}</td>
                    <td>{item.region_key}</td>
                    <td>
                      {item.previous_source ?? "無"} → {item.new_source ?? "無"}
                    </td>
                    <td>{item.reason}</td>
                    <td>{item.consecutive_recovery_hits}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <h4 className="m-0 pt-2 text-sm font-bold text-ink">資料模式切換稽核紀錄</h4>
        {audit !== null && modeAudit.length === 0 && (
          <p className="m-0 text-sm text-ink-muted">目前尚無資料模式切換紀錄。</p>
        )}
        {modeAudit.length > 0 && (
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">時間</th>
                  <th scope="col">動作</th>
                  <th scope="col">模式變更</th>
                  <th scope="col">操作者 / 角色</th>
                  <th scope="col">原因</th>
                </tr>
              </thead>
              <tbody>
                {modeAudit.map((entry) => (
                  <tr key={entry.audit_id}>
                    <td>{formatTime(entry.created_at)}</td>
                    <td>
                      <span
                        className={
                          entry.action === "permission_denied"
                            ? "status-badge status-danger"
                            : "status-badge status-confirmed"
                        }
                      >
                        {MODE_AUDIT_ACTION_LABELS[entry.action]}
                      </span>
                    </td>
                    <td>
                      {modeLabel(entry.previous_mode)} → {modeLabel(entry.new_mode)}
                    </td>
                    <td>
                      {entry.actor}（{entry.actor_role}）
                    </td>
                    <td>{entry.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
