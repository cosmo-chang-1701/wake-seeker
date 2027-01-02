import { useState } from "react";

import {
  fetchAisAudit,
  fetchAisCoverage,
  fetchAisSourcesStatus,
  fetchBatches,
  fetchModels,
  fetchStations,
} from "../api/client";
import { useApiData } from "../api/useApiData";
import { AisSourcesSection } from "../components/system/AisSourcesSection";
import { loadEvaluation } from "../components/system/evaluation";
import { EvaluationSection } from "../components/system/EvaluationSection";
import { ModelSection } from "../components/system/ModelSection";
import { StationSection } from "../components/system/StationSection";

/** 後端單頁上限，讓選單盡可能涵蓋所有批次 */
const BATCH_LIMIT = 200;

export function SystemPage() {
  const stations = useApiData("stations", fetchStations);
  const models = useApiData("models", fetchModels);
  const aisStatus = useApiData("ais-sources-status", fetchAisSourcesStatus);
  const aisCoverage = useApiData("ais-sources-coverage", fetchAisCoverage);
  const aisAudit = useApiData("ais-sources-audit", fetchAisAudit);
  const batches = useApiData("batches", (signal) => fetchBatches({ limit: BATCH_LIMIT }, signal));

  const [chosenId, setChosenId] = useState<string | null>(null);
  // 清單由新到舊；只有未手動選取時才跟著最新批次。
  // 指定的批次掉出清單也不可換成別批，否則分數會在使用者不知情下變成另一批的
  const batchId = chosenId ?? batches.data?.items[0]?.batch_id ?? null;

  const evaluation = useApiData(batchId ?? "", async (signal) =>
    batchId === null ? null : loadEvaluation(batchId, signal),
  );

  const sources = [stations, models, aisStatus, aisCoverage, aisAudit, batches, evaluation];

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 border-b border-rule pb-3">
        <div className="min-w-0">
          <h2 className="m-0 text-2xl leading-tight font-bold tracking-[-0.02em] text-ink">
            系統狀態
          </h2>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {/* 載入中不停用，鍵盤操作的焦點才不會遺失；重複點擊只會取消前一次請求 */}
          <button
            type="button"
            className="btn"
            onClick={() => sources.forEach((source) => source.reload())}
          >
            重新載入
          </button>
        </div>
      </div>
      <StationSection stations={stations} />
      <ModelSection models={models} />
      <AisSourcesSection
        aisStatus={aisStatus}
        aisCoverage={aisCoverage}
        aisAudit={aisAudit}
      />
      <EvaluationSection
        batches={batches}
        evaluation={evaluation}
        batchId={batchId}
        manuallyChosen={chosenId !== null}
        onSelectBatch={setChosenId}
      />
    </section>
  );
}
