import { useState } from "react";

import { fetchBatches, fetchModels, fetchStations } from "../api/client";
import { useApiData } from "../api/useApiData";
import { loadEvaluation } from "../components/system/evaluation";
import { EvaluationSection } from "../components/system/EvaluationSection";
import { ModelSection } from "../components/system/ModelSection";
import { StationSection } from "../components/system/StationSection";
import "../components/system/system.css";

/** 後端單頁上限，讓選單盡可能涵蓋所有批次 */
const BATCH_LIMIT = 200;

export function SystemPage() {
  const stations = useApiData("stations", fetchStations);
  const models = useApiData("models", fetchModels);
  const batches = useApiData("batches", (signal) => fetchBatches({ limit: BATCH_LIMIT }, signal));

  const [chosenId, setChosenId] = useState<string | null>(null);
  // 清單由新到舊；未手動選取時跟著最新批次
  const items = batches.data?.items ?? [];
  const selected = items.find((batch) => batch.batch_id === chosenId) ?? items[0];
  const batchId = selected?.batch_id ?? null;

  const evaluation = useApiData(batchId ?? "", async (signal) =>
    batchId === null ? null : loadEvaluation(batchId, signal),
  );

  const sources = [stations, models, batches, evaluation];

  return (
    <section className="system-page">
      <div className="page-header">
        <div className="page-header-text">
          <h2>系統狀態</h2>
        </div>
        <div className="page-actions">
          {/* 載入中不停用，鍵盤操作的焦點才不會遺失；重複點擊只會取消前一次請求 */}
          <button type="button" onClick={() => sources.forEach((source) => source.reload())}>
            重新載入
          </button>
        </div>
      </div>
      <StationSection stations={stations} />
      <ModelSection models={models} />
      <EvaluationSection
        batches={batches}
        evaluation={evaluation}
        batchId={batchId}
        onSelectBatch={setChosenId}
      />
    </section>
  );
}
