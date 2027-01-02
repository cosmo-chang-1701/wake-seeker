import { fetchPipelineRuns } from "../../api/client";
import type { RunRecord } from "../../api/types";
import { useApiData } from "../../api/useApiData";
import {
  formatTime,
  localizeStageNames,
  STAGE_LABELS,
  STAGE_STATE_LABELS,
} from "../../labels";
import { formatDuration } from "./format";
import { LoadingStatus } from "../LoadingStatus";
import { SectionError } from "./SectionError";

const RUN_LIMIT = 10;

function RunRow({ run }: { run: RunRecord }) {
  const errors = run.stages.filter((stage) => stage.error !== null);
  const badgeClass =
    run.status === "success"
      ? "status-badge status-confirmed"
      : run.status === "failed"
        ? "status-badge status-danger"
        : "status-badge status-pending";
  return (
    <tr>
      <td className="whitespace-nowrap">
        <span className={badgeClass}>{STAGE_STATE_LABELS[run.status]}</span>
      </td>
      <td className="whitespace-nowrap text-[0.8125rem] text-ink-muted">
        {formatTime(run.started_at)}
      </td>
      <td className="num-col">{formatDuration(run.duration_ms)}</td>
      <td>{run.stages.map((stage) => STAGE_LABELS[stage.stage]).join("、")}</td>
      <td>
        {errors.length === 0 ? (
          <span className="muted-value">無</span>
        ) : (
          errors.map((stage) => (
            <div key={stage.stage} className="text-danger-ink">
              {STAGE_LABELS[stage.stage]}：{localizeStageNames(stage.error ?? "")}
            </div>
          ))
        )}
      </td>
    </tr>
  );
}

interface RunHistorySectionProps {
  batchId: string;
  revision: number;
}

export function RunHistorySection({ batchId, revision }: RunHistorySectionProps) {
  const { data, error, loading, reload } = useApiData(`${batchId}:${revision}`, (signal) =>
    fetchPipelineRuns({ batch_id: batchId, limit: RUN_LIMIT }, signal),
  );
  return (
    <section
      className="surface-panel px-5 py-4 focus:outline-none"
      aria-label="執行紀錄"
      tabIndex={-1}
    >
      <h3 className="m-0 mb-2.5 text-base font-bold text-ink">執行紀錄</h3>
      <LoadingStatus loading={loading} text="執行紀錄載入中…" />
      {error !== null && (
        <SectionError subject="執行紀錄" message={error.message} onRetry={reload} />
      )}
      {data !== null && data.items.length === 0 && (
        <p className="m-0 text-sm text-ink-muted">此批次尚無執行紀錄。</p>
      )}
      {data !== null && data.items.length > 0 && (
        <>
          <p className="my-2 text-sm text-ink-muted tabular-nums">
            {data.total > data.items.length
              ? `顯示最新 ${data.items.length} 筆，共 ${data.total} 筆`
              : `共 ${data.total} 筆`}
          </p>
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">狀態</th>
                  <th scope="col">開始時間</th>
                  <th scope="col" className="num-col">
                    耗時
                  </th>
                  <th scope="col">執行階段</th>
                  <th scope="col">錯誤訊息</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((run) => (
                  <RunRow key={run.run_id} run={run} />
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
