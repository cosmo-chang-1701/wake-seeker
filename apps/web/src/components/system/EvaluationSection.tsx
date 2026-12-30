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
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">事件類型</th>
                  <th scope="col">TP</th>
                  <th scope="col">FP</th>
                  <th scope="col">FN</th>
                  <th scope="col">precision</th>
                  <th scope="col">recall</th>
                  <th scope="col">結果</th>
                </tr>
              </thead>
              <tbody>
                {report.scores.map((score) => (
                  <tr key={score.event_type}>
                    <th scope="row">{EVENT_TYPE_LABELS[score.event_type]}</th>
                    <td>{score.tp}</td>
                    <td>{score.fp}</td>
                    <td>{score.fn}</td>
                    <td>{formatRatio(score.precision)}</td>
                    <td>{formatRatio(score.recall)}</td>
                    <td>{score.passed ? "達標" : "未達標"}</td>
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
  onSelectBatch: (batchId: string) => void;
}

export function EvaluationSection({
  batches,
  evaluation,
  batchId,
  onSelectBatch,
}: EvaluationSectionProps) {
  const list = batches.data;
  const result = evaluation.data;
  return (
    <section className="system-section" aria-labelledby="system-evaluation">
      <h3 id="system-evaluation">合成資料評估報告</h3>
      <div className="system-limits">
        <p>
          限制：僅以合成資料評估，且只涵蓋單一批次，不代表真實環境的效能。多種子評估請執行{" "}
          <code>docker compose run --rm api python -m eval.run</code>。
        </p>
      </div>
      <SourceStatus label="批次清單" source={batches} />
      {list !== null && list.items.length === 0 && (
        <p>目前沒有資料批次。請先匯入資料批次並執行管線。</p>
      )}
      {list !== null && list.items.length > 1 && (
        <label>
          評估批次{" "}
          <select value={batchId ?? ""} onChange={(event) => onSelectBatch(event.target.value)}>
            {list.items.map((batch) => (
              <option key={batch.batch_id} value={batch.batch_id}>
                {batch.batch_id}（{batch.source_name}，{formatTime(batch.landed_at)}）
              </option>
            ))}
          </select>
        </label>
      )}
      {list !== null && list.total > list.items.length && (
        <p>
          僅列出最近 {list.items.length}／共 {list.total} 個批次。
        </p>
      )}
      {batchId !== null && (
        <>
          <p>評估對象批次：{batchId}</p>
          <SourceStatus label="評估報告" source={evaluation} />
          {result?.kind === "prerequisite" && (
            <p>尚無法評估：{localizeStageNames(result.message)}</p>
          )}
          {result?.kind === "report" && <Report report={result.report} />}
        </>
      )}
    </section>
  );
}
