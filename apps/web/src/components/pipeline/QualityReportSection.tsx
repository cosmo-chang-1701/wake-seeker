import { fetchQualityReport } from "../../api/client";
import type {
  MessageSource,
  QualityCorrelation,
  QualityReport,
  Reconciliation,
  SourceCounts,
} from "../../api/types";
import { useApiData } from "../../api/useApiData";
import {
  CONFIDENCE_LEVEL_LABELS,
  EVENT_TYPE_LABELS,
  localizeStageNames,
  MESSAGE_SOURCE_LABELS,
  RECONCILIATION_STATUS_LABELS,
} from "../../labels";
import { formatDifference } from "./format";
import { LoadingStatus } from "../LoadingStatus";
import { SectionError } from "./SectionError";

type Metric = Exclude<keyof SourceCounts, "balanced">;

/** 用詞與後端命令列報告的 _METRIC_LABELS 一致，兩邊才能互相對照 */
const METRIC_LABELS: Record<Metric, string> = {
  received: "接收",
  unique: "不重複",
  duplicate: "重複",
  late_arrival: "補傳",
  missing_value: "缺值",
  quarantined: "隔離",
  time_corrected: "時間校正",
  format_normalized: "格式正規化",
  valid: "有效",
};
const METRICS = Object.keys(METRIC_LABELS) as Metric[];
const SOURCES = Object.keys(MESSAGE_SOURCE_LABELS) as MessageSource[];

function balanceText(counts: SourceCounts): string {
  const verdict = counts.balanced ? "平衡" : "不平衡";
  return `收支${verdict}（接收 ${counts.received}；重複 ${counts.duplicate} + 有效 ${counts.valid} + 隔離 ${counts.quarantined}）`;
}

interface SourceTableProps {
  source: MessageSource;
  counts: SourceCounts;
  reconciliation: Reconciliation;
}

function SourceTable({ source, counts, reconciliation }: SourceTableProps) {
  return (
    <div className="min-w-0 overflow-x-auto rounded-[var(--radius-control)] border border-rule-subtle bg-hull-wash p-3">
      <table className="data-table">
        <caption>{MESSAGE_SOURCE_LABELS[source]}</caption>
        <thead>
          <tr>
            <th scope="col">指標</th>
            <th scope="col" className="num-col">
              預期
            </th>
            <th scope="col" className="num-col">
              實際
            </th>
            <th scope="col" className="num-col">
              差異
            </th>
            <th scope="col">結果</th>
          </tr>
        </thead>
        <tbody>
          {METRICS.map((metric) => {
            const item = reconciliation.items.find(
              (entry) => entry.source === source && entry.metric === metric,
            );
            const mismatched = item !== undefined && !item.matched;
            return (
              <tr
                key={metric}
                className={mismatched ? "bg-danger-bg font-bold text-danger-ink" : undefined}
              >
                <th scope="row">{METRIC_LABELS[metric]}</th>
                <td className="num-col">{item === undefined ? "—" : item.expected}</td>
                <td className="num-col">{item === undefined ? counts[metric] : item.actual}</td>
                <td className="num-col">
                  {item === undefined ? "—" : formatDifference(item.difference)}
                </td>
                <td>
                  {item === undefined ? (
                    <span className="muted-value">未對帳</span>
                  ) : item.matched ? (
                    <span className="font-semibold text-success-ink">一致</span>
                  ) : (
                    <span className="status-badge status-danger">不一致</span>
                  )}
                  {/* 筆數相同但成員不同也算不一致，需附樣本才看得出差在哪裡 */}
                  {mismatched && item.missing_samples.length > 0 && (
                    <div className="mt-0.5 text-[0.8125rem] font-normal [overflow-wrap:anywhere]">
                      缺少：{item.missing_samples.join("、")}
                    </div>
                  )}
                  {mismatched && item.unexpected_samples.length > 0 && (
                    <div className="mt-0.5 text-[0.8125rem] font-normal [overflow-wrap:anywhere]">
                      多出：{item.unexpected_samples.join("、")}
                    </div>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="mt-2 mb-0 text-[0.8125rem] text-ink-muted">{balanceText(counts)}</p>
    </div>
  );
}

function CorrelationSummary({ correlation }: { correlation: QualityCorrelation }) {
  if (correlation.status === "not_available") {
    const reason = correlation.reason === null ? "" : localizeStageNames(correlation.reason);
    return <p>關聯成功率：尚無（{reason}）</p>;
  }
  const { success_rate: rate, matched, evaluated, unmatched, levels, events } = correlation;
  return (
    <>
      <p>
        關聯成功率：{rate === null ? "無可評估的偵測" : `${(rate * 100).toFixed(1)}%`}（已關聯{" "}
        {matched} / 評估 {evaluated}，未關聯 {unmatched}）
      </p>
      <p>
        信心等級：
        {Object.entries(CONFIDENCE_LEVEL_LABELS)
          .map(([level, label]) => `${label} ${levels[level as keyof typeof levels]}`)
          .join("、")}
      </p>
      <p>
        候選事件：
        {Object.entries(events)
          .map(([type, total]) => `${EVENT_TYPE_LABELS[type as keyof typeof events]} ${total}`)
          .join("、")}
      </p>
    </>
  );
}

function EventComparison({ events }: { events: Reconciliation["events"] }) {
  if (events.length === 0) {
    return <p>注入與偵測事件：無對帳檔，未對照。</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="data-table">
        <caption>注入與偵測事件</caption>
        <thead>
          <tr>
            <th scope="col">事件類型</th>
            <th scope="col" className="num-col">
              注入
            </th>
            <th scope="col" className="num-col">
              偵測
            </th>
            <th scope="col" className="num-col">
              差異
            </th>
          </tr>
        </thead>
        <tbody>
          {events.map((entry) => (
            <tr key={entry.injection}>
              <th scope="row">{EVENT_TYPE_LABELS[entry.injection]}</th>
              <td className="num-col">{entry.injected}</td>
              <td className="num-col">{entry.detected ?? "尚無"}</td>
              <td className="num-col">
                {entry.difference === null ? "—" : formatDifference(entry.difference)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ReportBody({ report }: { report: QualityReport }) {
  const { reconciliation } = report;
  const verdictClass =
    reconciliation.status === "matched"
      ? "border-success-border bg-success-bg text-success-ink"
      : reconciliation.status === "mismatched"
        ? "border-danger-border bg-danger-bg text-danger-ink"
        : "border-rule bg-hull-wash text-ink-muted";
  return (
    <>
      <p
        className={`m-0 inline-flex flex-wrap items-center gap-2 rounded-[var(--radius-control)] border border-l-4 px-3 py-1.5 text-sm font-semibold ${verdictClass}`}
      >
        對帳結果：{RECONCILIATION_STATUS_LABELS[reconciliation.status]}
        {reconciliation.seed !== null && `（亂數種子 ${reconciliation.seed}）`}
      </p>
      {reconciliation.unreadable_files.length > 0 && (
        <p>無法讀取或解析的對帳檔：{reconciliation.unreadable_files.join("、")}</p>
      )}
      <div className="my-3 grid grid-cols-[repeat(auto-fit,minmax(21rem,1fr))] gap-4">
        {SOURCES.map((source) => (
          <SourceTable
            key={source}
            source={source}
            counts={report.sources[source]}
            reconciliation={reconciliation}
          />
        ))}
      </div>
      <p className="my-2 text-sm text-ink">合計：{balanceText(report.total)}</p>
      <div className="my-2 space-y-1 text-sm text-ink-muted">
        <CorrelationSummary correlation={report.correlation} />
      </div>
      <EventComparison events={reconciliation.events} />
    </>
  );
}

interface QualityReportSectionProps {
  batchId: string;
  /** 管線執行後遞增；併入 key 讓舊報告立即清除，重新載入失敗時才不會留下過期數字 */
  revision: number;
}

export function QualityReportSection({ batchId, revision }: QualityReportSectionProps) {
  const { data, error, loading, reload } = useApiData(`${batchId}:${revision}`, (signal) =>
    fetchQualityReport(batchId, signal),
  );
  return (
    <section
      className="surface-panel px-5 py-4 focus:outline-none"
      aria-label="資料品質報告"
      tabIndex={-1}
    >
      <h3 className="m-0 mb-2.5 text-base font-bold text-ink">資料品質報告</h3>
      <LoadingStatus loading={loading} text="品質報告載入中…" />
      {error !== null &&
        (error.code === "stage_prerequisite" ? (
          // 尚未跑完所需階段是正常狀態，以引導文字呈現而非錯誤警示；重試無濟於事，故不提供
          <p className="m-0 text-sm text-ink-muted">
            尚無法產生品質報告：{localizeStageNames(error.message)}
          </p>
        ) : (
          <SectionError
            subject="品質報告"
            message={localizeStageNames(error.message)}
            onRetry={reload}
          />
        ))}
      {data !== null && <div className="space-y-2 text-sm"><ReportBody report={data} /></div>}
    </section>
  );
}
