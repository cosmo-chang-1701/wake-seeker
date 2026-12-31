import { useCallback } from "react";

import { fetchDashboardSummary, fetchEvents } from "../api/client";
import type { ApiError } from "../api/client";
import { useApiData } from "../api/useApiData";
import { MetricCards } from "../components/overview/MetricCards";
import { PendingEvents } from "../components/overview/PendingEvents";
import { TrendChart } from "../components/overview/TrendChart";
import { useDispositionChanges } from "../dispositions";
import { formatTime } from "../labels";
import { StatusText } from "../components/StatusText";

/** 總覽只放快速跳轉用的最新幾筆（經驗值），完整清單在事件頁 */
const PENDING_LIMIT = 10;

interface LoadErrorProps {
  label: string;
  error: ApiError | null;
  /** 畫面上是否仍留有先前的資料 */
  stale: boolean;
}

function LoadError({ label, error, stale }: LoadErrorProps) {
  if (error === null) {
    return null;
  }
  return (
    <p role="alert">
      無法載入{label}：{error.message}
      {stale && <span> 以下為上次成功載入的資料。</span>}
    </p>
  );
}

export function OverviewPage() {
  const summary = useApiData("summary", fetchDashboardSummary);
  const pending = useApiData("pending", (signal) =>
    fetchEvents({ status: "pending", limit: PENDING_LIMIT }, signal),
  );
  const loading = summary.loading || pending.loading;

  const { reload: reloadSummary } = summary;
  const { reload: reloadPending } = pending;
  const reload = useCallback(() => {
    reloadSummary();
    reloadPending();
  }, [reloadSummary, reloadPending]);
  // 指標卡的待確認數須與下方清單一起更新，否則兩者互相矛盾
  useDispositionChanges(reload);

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 border-b border-rule pb-3">
        <div className="min-w-0">
          <h2 className="m-0 text-2xl leading-tight font-bold tracking-[-0.02em] text-ink">
            態勢總覽
          </h2>
          {summary.data !== null && summary.data.data_time !== null && (
            <p className="mt-1 mb-0 max-w-[68ch] text-sm text-ink-muted tabular-nums">
              指標依合成資料時間 {formatTime(summary.data.data_time)} 計算。
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {/* 載入中不停用，鍵盤操作的焦點才不會遺失；重複點擊只會取消前一次請求 */}
          <button type="button" className="btn" onClick={reload}>
            重新載入
          </button>
        </div>
      </div>

      <StatusText>{loading && "總覽資料載入中…"}</StatusText>

      <LoadError label="總覽指標" error={summary.error} stale={summary.data !== null} />
      {summary.data !== null && (
        <>
          {summary.data.data_time === null &&
            (summary.data.quality.valid + summary.data.quality.quarantined > 0 ? (
              // 訊息全數遭隔離時也沒有資料時間，請使用者載入資料無法解決問題
              <p className="empty-note">
                目前還沒有有效資料。請至<a href="#/pipeline">資料管線頁面</a>查看隔離原因。
              </p>
            ) : (
              <p className="empty-note">
                目前沒有任何資料。執行 <code>docker compose up</code>{" "}
                會自動載入示範合成資料，通常在啟動後不久即可就緒，請稍候再按「重新載入」。若仍沒有資料，可用{" "}
                <code>docker compose logs demo-data</code> 查看載入紀錄。
              </p>
            ))}
          <MetricCards summary={summary.data} />
        </>
      )}

      <div
        className={
          summary.data !== null && summary.data.data_time !== null
            ? "grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]"
            : "flex flex-col gap-4"
        }
      >
        {summary.data !== null && summary.data.data_time !== null && (
          <section className="surface-panel min-w-0 px-5 py-4">
            <h3 className="m-0 mb-3 text-base font-bold text-ink">事件趨勢</h3>
            <TrendChart buckets={summary.data.event_trend} />
          </section>
        )}

        <section className="surface-panel min-w-0 px-5 py-4">
          <h3 className="m-0 mb-3 text-base font-bold text-ink">待處理事件</h3>
          <LoadError label="待處理事件" error={pending.error} stale={pending.data !== null} />
          {pending.data !== null && <PendingEvents events={pending.data} />}
        </section>
      </div>
    </section>
  );
}
