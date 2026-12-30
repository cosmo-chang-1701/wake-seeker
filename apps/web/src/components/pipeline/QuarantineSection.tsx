import { useState } from "react";

import { fetchQuarantine } from "../../api/client";
import type { QuarantineReason } from "../../api/types";
import { useApiData } from "../../api/useApiData";
import { formatTime, MESSAGE_SOURCE_LABELS } from "../../labels";
import { LoadingStatus } from "../LoadingStatus";
import { SectionError } from "./SectionError";

const PAGE_SIZE = 50;

const REASON_LABELS: Record<string, string> = {
  missing_value: "缺值",
  invalid_value: "值不合法",
  out_of_range: "超出範圍",
  too_long: "文字過長",
  invalid_timestamp: "時間格式不合法",
  future_timestamp: "時間晚於接收時間",
  malformed_payload: "內容無法解析",
};

function reasonText({ reason, field }: QuarantineReason): string {
  // 後端可能新增代碼；原樣顯示比隱藏原因安全
  const label = Object.hasOwn(REASON_LABELS, reason) ? REASON_LABELS[reason] : reason;
  return field === "" ? label : `${label}（欄位 ${field}）`;
}

interface QuarantineSectionProps {
  batchId: string;
  revision: number;
}

export function QuarantineSection({ batchId, revision }: QuarantineSectionProps) {
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useApiData(`${batchId}:${revision}:${offset}`, (signal) =>
    fetchQuarantine({ batch_id: batchId, limit: PAGE_SIZE, offset }, signal),
  );
  // 重跑後總數可能變少，停留在超出範圍的頁面會看似沒有資料
  if (data !== null && offset > 0 && offset >= data.total) {
    setOffset(Math.max(0, Math.ceil(data.total / PAGE_SIZE) - 1) * PAGE_SIZE);
  }

  const atStart = loading || offset === 0;
  const atEnd = data === null || offset + PAGE_SIZE >= data.total;

  return (
    <section
      className="surface-panel px-5 py-4 focus:outline-none"
      aria-label="隔離資料"
      tabIndex={-1}
    >
      <h3 className="m-0 mb-2.5 text-base font-bold text-ink">隔離資料</h3>
      <LoadingStatus loading={loading} text="隔離資料載入中…" />
      {error !== null && (
        <SectionError subject="隔離資料" message={error.message} onRetry={reload} />
      )}
      {data !== null && <p className="my-2 text-sm text-ink-muted tabular-nums">共 {data.total} 筆</p>}
      {data !== null && data.items.length > 0 && (
        <div className="overflow-x-auto">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">來源</th>
                <th scope="col">接收時間</th>
                <th scope="col">隔離原因</th>
                <th scope="col">原始訊息</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => (
                <tr key={item.raw_id}>
                  <td className="whitespace-nowrap">{MESSAGE_SOURCE_LABELS[item.source]}</td>
                  <td className="whitespace-nowrap text-[0.8125rem] text-ink-muted">
                    {formatTime(item.received_at)}
                  </td>
                  <td>{item.reasons.map(reasonText).join("、")}</td>
                  <td>
                    <details>
                      <summary>原文</summary>
                      <pre className="mt-1.5 max-w-[40rem] rounded-[var(--radius-control)] border border-rule bg-hull-wash px-3 py-2.5 whitespace-pre-wrap [overflow-wrap:anywhere]">
                        {item.raw_payload}
                      </pre>
                    </details>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {/* 換頁載入中保留按鈕且只標 aria-disabled，鍵盤操作的焦點才不會遺失 */}
      {(offset > 0 || data === null || data.total > PAGE_SIZE) && (
        <div className="mt-3 flex items-center gap-3 text-sm tabular-nums">
          <button
            type="button"
            className="btn"
            aria-disabled={atStart}
            onClick={() => {
              if (!atStart) {
                setOffset(offset - PAGE_SIZE);
              }
            }}
          >
            上一頁
          </button>
          <span>第 {offset / PAGE_SIZE + 1} 頁</span>
          <button
            type="button"
            className="btn"
            aria-disabled={atEnd}
            onClick={() => {
              if (!atEnd) {
                setOffset(offset + PAGE_SIZE);
              }
            }}
          >
            下一頁
          </button>
        </div>
      )}
    </section>
  );
}
