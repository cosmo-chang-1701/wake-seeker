import type { BatchItem, EvaluationReport, ItemList } from "../../api/types";
import type { ApiData } from "../../api/useApiData";
import { EVENT_TYPE_LABELS, formatTime, localizeStageNames } from "../../labels";
import type { EvaluationResult } from "./evaluation";
import { SourceStatus } from "./SourceStatus";

function formatRatio(value: number | null): string {
  return value === null ? "無法計算" : value.toFixed(3);
}

function formatCount(value: number | null): string {
  return value === null ? "無" : String(value);
}

function Report({ report }: { report: EvaluationReport }) {
  const { thresholds } = report;
  return (
    <>
      <p>
        通過門檻：precision ≥ {thresholds.min_precision}、recall ≥ {thresholds.min_recall}
        ；AIS 中斷與感測站異常比對的最小時間重疊比（IoU）{thresholds.gap_min_iou}。
      </p>
      {report.status === "no_ground_truth" ? (
        <p>此批次沒有對應的 ground truth 對帳檔，因此無法評分。</p>
      ) : (
        <>
          <p>
            亂數種子 {formatCount(report.seed)}；注入的無 AIS 目標{" "}
            {formatCount(report.dark_targets_injected)} 個，找到{" "}
            {formatCount(report.dark_targets_found)} 個；無法追溯的事件{" "}
            {formatCount(report.untraceable_events)} 件。
          </p>
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">事件類型</th>
                  <th scope="col" className="num-col">
                    TP
                  </th>
                  <th scope="col" className="num-col">
                    FP
                  </th>
                  <th scope="col" className="num-col">
                    FN
                  </th>
                  <th scope="col" className="num-col">
                    precision
                  </th>
                  <th scope="col" className="num-col">
                    recall
                  </th>
                  <th scope="col">結果</th>
                </tr>
              </thead>
              <tbody>
                {report.scores.map((score) => (
                  <tr key={score.event_type}>
                    <th scope="row">{EVENT_TYPE_LABELS[score.event_type]}</th>
                    <td className="num-col">{score.tp}</td>
                    <td className="num-col">{score.fp}</td>
                    <td className="num-col">{score.fn}</td>
                    <td className="num-col">{formatRatio(score.precision)}</td>
                    <td className="num-col">{formatRatio(score.recall)}</td>
                    <td className="whitespace-nowrap">
                      <span
                        className={
                          score.passed
                            ? "status-badge status-confirmed"
                            : "status-badge status-danger"
                        }
                      >
                        {score.passed ? "達標" : "未達標"}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {report.unreadable_files.length > 0 && (
        <p>無法讀取的對帳檔：{report.unreadable_files.join("、")}</p>
      )}
    </>
  );
}

interface EvaluationSectionProps {
  batches: ApiData<ItemList<BatchItem>>;
  evaluation: ApiData<EvaluationResult | null>;
  batchId: string | null;
  manuallyChosen: boolean;
  onSelectBatch: (batchId: string) => void;
}

export function EvaluationSection({
  batches,
  evaluation,
  batchId,
  manuallyChosen,
  onSelectBatch,
}: EvaluationSectionProps) {
  const list = batches.data;
  const result = evaluation.data;
  // 手動指定的批次可能被新批次擠出單頁上限，仍要留在選單中，避免選單顯示成別批
  const missing =
    list !== null && batchId !== null && !list.items.some((batch) => batch.batch_id === batchId);
  return (
    <section className="surface-panel px-5 py-4" aria-labelledby="system-evaluation">
      <h3 id="system-evaluation" className="m-0 mb-2.5 text-base font-bold text-ink">
        合成資料評估報告
      </h3>
      {/* 限制說明緊鄰分數呈現，避免合成資料的成績被當成實際效能 */}
      <div className="mb-3.5 rounded-[var(--radius-control)] border border-l-4 border-warning-border bg-warning-bg px-3.5 py-2.5 text-sm text-warning-ink">
        <p className="m-0">
          限制：僅以合成資料評估，且只涵蓋單一批次，不代表真實環境的效能。多種子評估請執行{" "}
          <code>docker compose run --rm api python -m eval.run</code>。
        </p>
      </div>
      <SourceStatus label="批次清單" source={batches} />
      {list !== null && list.items.length === 0 && batchId === null && (
        <p className="my-2 text-sm text-ink-muted">目前沒有資料批次。請先匯入資料批次並執行管線。</p>
      )}
      {/* 手動選過後保留選單，註記消失時焦點才不會遺失；清單為空時沒有可改選的批次 */}
      {list !== null && list.items.length > (manuallyChosen ? 0 : 1) && (
        <label className="my-2 inline-flex flex-wrap items-center gap-2 text-sm font-semibold text-ink-muted">
          評估批次{" "}
          <select
            className="field-control font-medium text-ink"
            value={batchId ?? ""}
            onChange={(event) => onSelectBatch(event.target.value)}
          >
            {missing && <option value={batchId}>{batchId}（不在目前載入的清單中）</option>}
            {list.items.map((batch) => (
              <option key={batch.batch_id} value={batch.batch_id}>
                {batch.batch_id}（{batch.source_name}，{formatTime(batch.landed_at)}）
              </option>
            ))}
          </select>
        </label>
      )}
      {missing && (
        <p className="my-2 text-sm text-ink-muted">
          選取的批次不在目前載入的清單中，以下評估仍屬於批次 {batchId}。
        </p>
      )}
      {list !== null && list.total > list.items.length && (
        <p className="my-2 text-sm text-ink-muted tabular-nums">
          僅列出最近 {list.items.length}／共 {list.total} 個批次。
        </p>
      )}
      {batchId !== null && (
        <div className="mt-2 space-y-2 text-sm text-ink-muted">
          <p className="m-0 font-mono text-[0.8125rem] text-ink">評估對象批次：{batchId}</p>
          <SourceStatus label="評估報告" source={evaluation} />
          {result?.kind === "prerequisite" && (
            <p className="m-0">尚無法評估：{localizeStageNames(result.message)}</p>
          )}
          {result?.kind === "report" && <Report report={result.report} />}
        </div>
      )}
    </section>
  );
}
