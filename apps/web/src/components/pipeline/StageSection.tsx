import type { BatchItem, ProcessingStage, StageState } from "../../api/types";
import { formatTime, STAGE_LABELS, STAGE_STATE_LABELS } from "../../labels";
import { formatCount, formatDuration } from "./format";

const STAGE_STATE_BADGES: Record<StageState, string> = {
  success: "status-badge status-confirmed",
  failed: "status-badge status-danger",
  stale: "status-badge status-pending",
  not_run: "status-badge status-false_positive",
};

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
      <p className="feedback-banner feedback-error">
        注意：批次 {outcome.batchId} {outcome.text}
      </p>
    );
  }
  return (
    <p className="feedback-banner feedback-success">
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
    <section className="surface-panel px-5 py-4">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
        <div>
          <h3 className="m-0 text-base font-bold text-ink">各階段狀態</h3>
          <p className="mt-0.5 mb-0 font-mono text-[0.8125rem] text-ink-muted tabular-nums">
            批次 {batchId}
          </p>
        </div>
        <button
          type="button"
          className="btn btn-primary"
          aria-disabled={busy}
          onClick={() => start()}
        >
          執行完整管線
        </button>
      </div>
      {/* live region 必須先存在於畫面，之後填入的訊息才會被讀出 */}
      {/* oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- <output> 是行內片語元素，不能容納段落，樣式也以 role 選取 */}
      <div role="status">
        {running !== null && (
          <p className="mb-2 text-sm text-ink-muted">
            正在對批次 {running.batchId} 執行
            {running.stage === undefined ? "完整管線" : `「${STAGE_LABELS[running.stage]}」階段`}
            ，可能需要數十秒，請稍候。
          </p>
        )}
        {outcome !== null && <RunMessage outcome={outcome} />}
      </div>
      {batch === undefined ? (
        <p className="m-0 text-sm text-ink-muted">
          批次 {batchId} 不在目前載入的批次清單中，無法顯示各階段狀態；其他區塊仍為此批次的資料。
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">階段</th>
                <th scope="col">狀態</th>
                <th scope="col" className="num-col">
                  輸入
                </th>
                <th scope="col" className="num-col">
                  輸出
                </th>
                <th scope="col" className="num-col">
                  新增
                </th>
                <th scope="col" className="num-col">
                  耗時
                </th>
                <th scope="col">完成時間</th>
                <th scope="col">操作</th>
              </tr>
            </thead>
            <tbody>
              {batch.stages.map((entry, index) => {
                const { stage } = entry;
                return (
                  <tr key={stage}>
                    {/* 管線具備真實先後順序，以 CSS 偽元素呈現序號不影響 DOM textContent 與螢幕閱讀器 */}
                    <th
                      scope="row"
                      data-step={index + 1}
                      className="whitespace-nowrap before:mr-2 before:inline-flex before:h-5 before:w-5 before:items-center before:justify-center before:rounded-[2px] before:bg-hull-wash before:text-xs before:font-semibold before:text-ink-muted before:content-[attr(data-step)]"
                    >
                      {STAGE_LABELS[stage]}
                    </th>
                    <td className="whitespace-nowrap">
                      <span className={STAGE_STATE_BADGES[entry.state]}>
                        {STAGE_STATE_LABELS[entry.state]}
                      </span>
                    </td>
                    <td className="num-col">{formatCount(entry.input_count)}</td>
                    <td className="num-col">{formatCount(entry.output_count)}</td>
                    <td className="num-col">{formatCount(entry.new_count)}</td>
                    <td className="num-col">{formatDuration(entry.duration_ms)}</td>
                    <td className="whitespace-nowrap text-[0.8125rem] text-ink-muted">
                      {entry.finished_at === null ? "—" : formatTime(entry.finished_at)}
                    </td>
                    <td className="whitespace-nowrap">
                      {stage === "landing" ? (
                        <span className="text-[0.8125rem] text-ink-muted">於匯入時完成</span>
                      ) : (
                        <button
                          type="button"
                          className="btn btn-sm"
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
