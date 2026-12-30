import type { BatchItem, ProcessingStage } from "../../api/types";
import { formatTime, STAGE_LABELS, STAGE_STATE_LABELS } from "../../labels";
import { formatCount, formatDuration } from "./format";

export interface RunningState {
  batchId: string;
  /** 未指定代表完整管線 */
  stage?: ProcessingStage;
}

export type RunOutcome =
  | { tone: "success"; batchId: string; staleStages: ProcessingStage[] }
  | { tone: "error"; batchId: string; text: string };

function RunMessage({ outcome }: { outcome: RunOutcome }) {
  if (outcome.tone === "error") {
    return (
      <p className="pipeline-feedback pipeline-feedback-error">
        注意：批次 {outcome.batchId} {outcome.text}
      </p>
    );
  }
  return (
    <p className="pipeline-feedback pipeline-feedback-success">
      成功：批次 {outcome.batchId} 執行完成。
      {outcome.staleStages.length > 0 &&
        `下游結果已過期，請接著依序重跑：${outcome.staleStages
          .map((stage) => STAGE_LABELS[stage])
          .join("、")}。`}
    </p>
  );
}

interface StageSectionProps {
  batchId: string;
  /** 所選批次不在目前載入的清單時為 undefined */
  batch: BatchItem | undefined;
  running: RunningState | null;
  outcome: RunOutcome | null;
  onRun: (batchId: string, stage?: ProcessingStage) => void;
}

export function StageSection({ batchId, batch, running, outcome, onRun }: StageSectionProps) {
  const busy = running !== null;
  // 按鈕以 aria-disabled 取代 disabled，執行期間鍵盤焦點才不會遺失；須自行擋下點擊
  function start(stage?: ProcessingStage) {
    if (!busy) {
      onRun(batchId, stage);
    }
  }
  return (
    <section className="pipeline-section">
      <div className="surface-card-header">
        <div>
          <h3>各階段狀態</h3>
          <p className="pipeline-meta">批次 {batchId}</p>
        </div>
        <button type="button" className="button-primary" aria-disabled={busy} onClick={() => start()}>
          執行完整管線
        </button>
      </div>
      {/* live region 必須先存在於畫面，之後填入的訊息才會被讀出 */}
      <div role="status">
        {running !== null && (
          <p>
            正在對批次 {running.batchId} 執行
            {running.stage === undefined ? "完整管線" : `「${STAGE_LABELS[running.stage]}」階段`}
            ，可能需要數十秒，請稍候。
          </p>
        )}
        {outcome !== null && <RunMessage outcome={outcome} />}
      </div>
      {batch === undefined ? (
        <p>批次 {batchId} 不在目前載入的批次清單中，無法顯示各階段狀態；其他區塊仍為此批次的資料。</p>
      ) : (
      <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th scope="col">階段</th>
              <th scope="col">狀態</th>
              <th scope="col">輸入</th>
              <th scope="col">輸出</th>
              <th scope="col">新增</th>
              <th scope="col">耗時</th>
              <th scope="col">完成時間</th>
              <th scope="col">操作</th>
            </tr>
          </thead>
          <tbody>
            {batch.stages.map((entry) => {
              const { stage } = entry;
              return (
                <tr key={stage}>
                  <th scope="row">{STAGE_LABELS[stage]}</th>
                  <td>{STAGE_STATE_LABELS[entry.state]}</td>
                  <td>{formatCount(entry.input_count)}</td>
                  <td>{formatCount(entry.output_count)}</td>
                  <td>{formatCount(entry.new_count)}</td>
                  <td>{formatDuration(entry.duration_ms)}</td>
                  <td>{entry.finished_at === null ? "—" : formatTime(entry.finished_at)}</td>
                  <td>
                    {stage === "landing" ? (
                      "於匯入時完成"
                    ) : (
                      <button
                        type="button"
                        aria-label={`重跑此階段：${STAGE_LABELS[stage]}`}
                        aria-disabled={busy}
                        onClick={() => start(stage)}
                      >
                        重跑此階段
                      </button>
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
  );
}
