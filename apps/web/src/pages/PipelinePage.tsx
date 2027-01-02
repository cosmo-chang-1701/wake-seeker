import { useRef, useState } from "react";

import { ApiError, fetchBatches, isResultUnknown, runPipeline } from "../api/client";
import type { ProcessingStage } from "../api/types";
import { useApiData } from "../api/useApiData";
import { lastValidOffset, Pager } from "../components/Pager";
import { BatchList } from "../components/pipeline/BatchList";
import { QualityReportSection } from "../components/pipeline/QualityReportSection";
import { QuarantineSection } from "../components/pipeline/QuarantineSection";
import { RunHistorySection } from "../components/pipeline/RunHistorySection";
import {
  StageSection,
  type RunningState,
  type RunOutcome,
} from "../components/pipeline/StageSection";
import { localizeStageNames } from "../labels";
import { StatusText } from "../components/StatusText";

const BATCH_PAGE_SIZE = 20;

function failureText(cause: unknown): string {
  if (!(cause instanceof ApiError)) {
    return "執行失敗：發生未預期的錯誤。";
  }
  const message = localizeStageNames(cause.message);
  // 結果不明時伺服器可能仍在執行
  if (isResultUnknown(cause)) {
    return `無法確認是否執行完成：${message}請查看執行紀錄後再決定是否重跑。`;
  }
  return `執行失敗：${message}`;
}

export function PipelinePage() {
  // requestedOffset 是使用者要求的頁次；batches.data.offset 是畫面資料實際所屬的頁次。
  // 換頁載入中或失敗時兩者不同
  const [requestedOffset, setRequestedOffset] = useState(0);
  // key 固定不含頁次：換頁載入中與失敗時保留前一頁資料，各區塊才不會卸載而遺失焦點
  const batches = useApiData("batches", async (signal) => {
    const load = (at: number) => fetchBatches({ limit: BATCH_PAGE_SIZE, offset: at }, signal);
    const result = await load(requestedOffset);
    if (requestedOffset === 0 || requestedOffset < result.total) {
      return { ...result, offset: requestedOffset };
    }
    // 總數變少後原頁次已超出範圍，改取最後一個有效頁。
    // 刻意只修正一次，避免總數持續變動時連續請求；若兩次請求之間又變少而得到空白頁，
    // 使用者按「重新載入」或「上一頁」即可回到有資料的頁面
    const last = lastValidOffset(result.total, BATCH_PAGE_SIZE);
    const clamped = await load(last);
    // 已被較新的請求取代時，不可覆蓋使用者後來選的頁次
    if (!signal.aborted) {
      setRequestedOffset(last);
    }
    return { ...clamped, offset: last };
  });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [running, setRunning] = useState<RunningState | null>(null);
  const [outcome, setOutcome] = useState<RunOutcome | null>(null);
  const [revision, setRevision] = useState(0);
  // state 要到下次 render 才更新，擋連點需要同步的旗標
  const inFlight = useRef(false);

  const items = batches.data?.items ?? [];
  // 只有使用者尚未指定時才預設最新批次；指定的批次掉出清單也不可自行換成別批
  const activeId = selectedId ?? items[0]?.batch_id;
  const activeBatch = items.find((batch) => batch.batch_id === activeId);

  function select(batchId: string) {
    if (batchId !== activeId) {
      setSelectedId(batchId);
      setOutcome(null);
    }
  }

  function changePage(next: number) {
    // 固定目前批次：它不在新的一頁時，也不可換成該頁的第一筆
    if (activeId !== undefined) {
      setSelectedId(activeId);
    }
    setRequestedOffset(next);
    batches.reload();
  }

  function reload() {
    // 固定目前批次：清單裡有更新的批次落地時，畫面不應跳走
    if (activeId !== undefined) {
      setSelectedId(activeId);
    }
    setRevision((previous) => previous + 1);
    batches.reload();
  }

  async function run(batchId: string, stage?: ProcessingStage) {
    if (inFlight.current) {
      return;
    }
    inFlight.current = true;
    // 固定目前批次：重新載入清單時若有更新的批次落地，畫面不應跳走
    setSelectedId(batchId);
    setRunning({ batchId, stage });
    setOutcome(null);
    try {
      const result = await runPipeline(batchId, stage);
      setOutcome({ tone: "success", batchId, staleStages: result.stale_stages });
    } catch (cause) {
      setOutcome({ tone: "error", batchId, text: failureText(cause) });
    } finally {
      inFlight.current = false;
      setRunning(null);
      // 失敗也可能已寫入部分階段與執行紀錄，一律重新載入
      setRevision((previous) => previous + 1);
      batches.reload();
    }
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 border-b border-rule pb-3">
        <div className="min-w-0">
          <h2 className="m-0 text-2xl leading-tight font-bold tracking-[-0.02em] text-ink">
            資料管線
          </h2>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {/* 載入中不停用，鍵盤操作的焦點才不會遺失；重複點擊只會取消前一次請求 */}
          <button type="button" className="btn" onClick={reload}>
            重新載入
          </button>
        </div>
      </div>
      {/* 常駐的 live region：已有資料或清單為空時重新載入，也看得到、讀得到進行中 */}
      <StatusText>{batches.loading && "批次清單載入中…"}</StatusText>
      {batches.error !== null && <p role="alert">無法載入批次清單：{batches.error.message}</p>}
      {batches.error !== null && batches.data !== null && (
        <p className="empty-note">
          {requestedOffset === batches.data.offset
            ? "以下批次清單與各階段狀態是前次載入的內容，可能已過時。"
            : `第 ${requestedOffset / BATCH_PAGE_SIZE + 1} 頁載入失敗，以下仍為前次載入的第 ${
                batches.data.offset / BATCH_PAGE_SIZE + 1
              } 頁內容，批次清單與各階段狀態可能已過時。`}
        </p>
      )}
      {batches.data !== null && activeId === undefined && (
        <p className="empty-note">
          目前沒有任何批次。執行 <code>docker compose up</code>{" "}
          會自動載入示範資料；若未出現，請查看 <code>docker compose logs demo-data</code>
          。手動匯入方式請參閱 README。
        </p>
      )}
      {batches.data !== null && activeId !== undefined && (
        <>
          <BatchList
            batches={items}
            total={batches.data.total}
            offset={batches.data.offset}
            pageSize={BATCH_PAGE_SIZE}
            selectedId={activeId}
            onSelect={select}
          >
            <Pager
              label="批次清單分頁"
              offset={requestedOffset}
              pageSize={BATCH_PAGE_SIZE}
              total={batches.data.total}
              loading={batches.loading}
              onChange={changePage}
            />
          </BatchList>
          <StageSection
            batchId={activeId}
            batch={activeBatch}
            running={running}
            outcome={outcome}
            onRun={run}
          />
          {/* 以批次為 key 重新掛載，換批次時隔離分頁隨之歸零 */}
          <QualityReportSection
            key={`report-${activeId}`}
            batchId={activeId}
            revision={revision}
          />
          <QuarantineSection
            key={`quarantine-${activeId}`}
            batchId={activeId}
            revision={revision}
          />
          <RunHistorySection
            key={`runs-${activeId}`}
            batchId={activeId}
            revision={revision}
          />
        </>
      )}
    </section>
  );
}
