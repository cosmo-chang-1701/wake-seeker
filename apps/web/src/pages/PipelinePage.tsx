import { useRef, useState } from "react";

import { ApiError, fetchBatches, runPipeline } from "../api/client";
import type { ProcessingStage } from "../api/types";
import { useApiData } from "../api/useApiData";
import { BatchList } from "../components/pipeline/BatchList";
import { QualityReportSection } from "../components/pipeline/QualityReportSection";
import { QuarantineSection } from "../components/pipeline/QuarantineSection";
import { RunHistorySection } from "../components/pipeline/RunHistorySection";
import {
  StageSection,
  type RunningState,
  type RunOutcome,
} from "../components/pipeline/StageSection";
import "../components/pipeline/pipeline.css";

/** upstream_* 為 nginx.conf 自訂的 504／502 錯誤代碼 */
const UNKNOWN_RESULT_CODES = new Set([
  "network_error",
  "invalid_response",
  "upstream_timeout",
  "upstream_unavailable",
]);

function failureText(cause: unknown): string {
  if (!(cause instanceof ApiError)) {
    return "執行失敗：發生未預期的錯誤。";
  }
  // 沒有收到後端的結果時（含反向代理回覆的逾時與連線中斷），伺服器可能仍在執行，不可斷言失敗
  if (UNKNOWN_RESULT_CODES.has(cause.code)) {
    return `無法確認是否執行完成：${cause.message}請查看執行紀錄後再決定是否重跑。`;
  }
  return `執行失敗：${cause.message}`;
}

export function PipelinePage() {
  const batches = useApiData("batches", (signal) => fetchBatches({}, signal));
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
    <section>
      <h2>資料管線</h2>
      {batches.loading && batches.data === null && <p role="status">批次清單載入中…</p>}
      {batches.error !== null && <p role="alert">無法載入批次清單：{batches.error.message}</p>}
      {batches.error !== null && batches.data !== null && (
        <p>以下批次清單與各階段狀態是前次載入的內容，可能已過時。</p>
      )}
      {batches.data !== null && activeId === undefined && (
        <p>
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
            selectedId={activeId}
            onSelect={select}
          />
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
