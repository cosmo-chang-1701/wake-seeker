import type { ReactNode } from "react";

import type { BatchItem, StageState } from "../../api/types";
import { formatTime, STAGE_STATE_LABELS } from "../../labels";

/** 依需要處理的急迫程度取最嚴重者：失敗、過期，其次才是尚未跑完 */
function overallState(batch: BatchItem): string {
  const has = (state: StageState) => batch.stages.some((stage) => stage.state === state);
  if (has("failed")) {
    return STAGE_STATE_LABELS.failed;
  }
  if (has("stale")) {
    return STAGE_STATE_LABELS.stale;
  }
  // 原始落地必定已執行，用「未執行」描述整個批次會誤導
  return has("not_run") ? "未完成" : STAGE_STATE_LABELS.success;
}

interface BatchListProps {
  batches: BatchItem[];
  total: number;
  /** batches 這一頁的位移，不一定是使用者剛要求的頁次 */
  offset: number;
  pageSize: number;
  /** 分頁列 */
  children: ReactNode;
  selectedId: string;
  onSelect: (batchId: string) => void;
}

export function BatchList({
  batches,
  total,
  offset,
  pageSize,
  children,
  selectedId,
  onSelect,
}: BatchListProps) {
  return (
    <section className="surface-panel px-5 py-4">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 className="m-0 text-base font-bold text-ink">批次清單</h3>
        <p className="m-0 text-[0.8125rem] text-ink-muted tabular-nums">
          {total > pageSize && batches.length > 0
            ? `第 ${offset + 1}–${offset + batches.length} 筆，共 ${total} 筆`
            : `共 ${total} 筆`}
        </p>
      </div>
      <div className="overflow-x-auto">
        <table className="data-table">
          <thead>
            <tr>
              <th scope="col">來源名稱</th>
              <th scope="col">批次編號</th>
              <th scope="col">訊息數</th>
              <th scope="col">落地時間</th>
              <th scope="col">整體狀態</th>
              <th scope="col">操作</th>
            </tr>
          </thead>
          <tbody>
            {batches.map((batch) => (
              <tr
                key={batch.batch_id}
                aria-current={batch.batch_id === selectedId ? "true" : undefined}
              >
                <td>{batch.source_name}</td>
                <td className="font-mono text-[0.8125rem]">{batch.batch_id}</td>
                <td>{batch.message_count}</td>
                <td className="whitespace-nowrap text-[0.8125rem] text-ink-muted">
                  {formatTime(batch.landed_at)}
                </td>
                <td className="whitespace-nowrap">{overallState(batch)}</td>
                <td className="whitespace-nowrap">
                  <button
                    type="button"
                    className="btn py-1 text-[0.8125rem]"
                    aria-label={`檢視批次 ${batch.batch_id}`}
                    onClick={() => onSelect(batch.batch_id)}
                  >
                    檢視
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {children}
    </section>
  );
}
