import { fetchPipelineRuns } from "../../api/client";
import type { RunRecord } from "../../api/types";
import { useApiData } from "../../api/useApiData";
import { formatTime, STAGE_LABELS, STAGE_STATE_LABELS } from "../../labels";
import { formatDuration } from "./format";

const RUN_LIMIT = 10;

function RunRow({ run }: { run: RunRecord }) {
  const errors = run.stages.filter((stage) => stage.error !== null);
  return (
    <tr>
      <td>{STAGE_STATE_LABELS[run.status]}</td>
      <td>{formatTime(run.started_at)}</td>
      <td>{formatDuration(run.duration_ms)}</td>
      <td>{run.stages.map((stage) => STAGE_LABELS[stage.stage]).join("、")}</td>
      <td>
        {errors.length === 0
          ? "無"
          : errors.map((stage) => (
              <div key={stage.stage}>
                {STAGE_LABELS[stage.stage]}：{stage.error}
              </div>
            ))}
      </td>
    </tr>
  );
}

interface RunHistorySectionProps {
  batchId: string;
  revision: number;
}

export function RunHistorySection({ batchId, revision }: RunHistorySectionProps) {
  const { data, error, loading } = useApiData(`${batchId}:${revision}`, (signal) =>
    fetchPipelineRuns({ batch_id: batchId, limit: RUN_LIMIT }, signal),
  );
  return (
    <section className="pipeline-section" aria-label="執行紀錄">
      <h3>執行紀錄</h3>
      {loading && <p role="status">執行紀錄載入中…</p>}
      {error !== null && <p role="alert">無法載入執行紀錄：{error.message}</p>}
      {data !== null && data.items.length === 0 && <p>此批次尚無執行紀錄。</p>}
      {data !== null && data.items.length > 0 && (
        <>
          <p>
            {data.total > data.items.length
              ? `顯示最新 ${data.items.length} 筆，共 ${data.total} 筆`
              : `共 ${data.total} 筆`}
          </p>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">狀態</th>
                  <th scope="col">開始時間</th>
                  <th scope="col">耗時</th>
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
