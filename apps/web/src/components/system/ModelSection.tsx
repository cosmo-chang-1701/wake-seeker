import type { DarkTargetLabel, ItemList, ModelItem } from "../../api/types";
import type { ApiData } from "../../api/useApiData";
import { formatTime } from "../../labels";
import { SourceStatus } from "./SourceStatus";

const MODEL_LABELS: Record<DarkTargetLabel, string> = {
  known_vessel: "已知船舶",
  unknown_target: "未知目標",
  noise: "雜訊",
};

const LABELS = Object.keys(MODEL_LABELS) as DarkTargetLabel[];

/** 單次推論常不到 1 毫秒，保留三位小數才不會顯示成 0 */
function formatDuration(value: number | null): string {
  return value === null
    ? "無"
    : `${value.toLocaleString("zh-TW", { maximumFractionDigits: 3 })} ms`;
}

export function ModelSection({ models }: { models: ApiData<ItemList<ModelItem>> }) {
  const { data } = models;
  return (
    <section className="surface-panel px-5 py-4" aria-labelledby="system-models">
      <h3 id="system-models" className="m-0 mb-2.5 text-base font-bold text-ink">
        分類模型
      </h3>
      <SourceStatus label="模型統計" source={models} />
      {data !== null && data.items.length === 0 && (
        <p className="my-2 text-sm text-ink-muted">目前沒有模型資訊。</p>
      )}
      {data !== null && data.items.length > 0 && (
        <>
          <p className="my-2 text-sm text-ink-muted">
            每次推論都會記錄，因此重跑管線會增加推論次數。偵測筆數為相異偵測數，各類別欄位只計每筆偵測的最新一次推論，加總等於偵測筆數。
          </p>
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">模型</th>
                  <th scope="col">版本</th>
                  <th scope="col">特徵版本</th>
                  <th scope="col">使用狀態</th>
                  <th scope="col" className="num-col">
                    推論次數
                  </th>
                  <th scope="col" className="num-col">
                    偵測筆數
                  </th>
                  {LABELS.map((label) => (
                    <th key={label} scope="col" className="num-col">
                      {MODEL_LABELS[label]}
                    </th>
                  ))}
                  <th scope="col" className="num-col">
                    平均耗時
                  </th>
                  <th scope="col" className="num-col">
                    最長耗時
                  </th>
                  <th scope="col">最後推論時間</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((model) => (
                  <tr
                    key={`${model.model_name}|${model.model_version}|${model.feature_version}`}
                  >
                    <th scope="row">{model.model_name}</th>
                    <td className="font-mono text-[0.8125rem]">{model.model_version}</td>
                    <td className="font-mono text-[0.8125rem]">{model.feature_version}</td>
                    <td className="whitespace-nowrap">
                      <span
                        className={
                          model.is_active
                            ? "status-badge status-confirmed"
                            : "status-badge status-false_positive"
                        }
                      >
                        {model.is_active ? "使用中" : "未使用"}
                      </span>
                    </td>
                    <td className="num-col">{model.inference_count}</td>
                    <td className="num-col">{model.detection_count}</td>
                    {LABELS.map((label) => (
                      <td key={label} className="num-col">
                        {model.label_counts[label]}
                      </td>
                    ))}
                    <td className="num-col">{formatDuration(model.avg_duration_ms)}</td>
                    <td className="num-col">{formatDuration(model.max_duration_ms)}</td>
                    <td className="whitespace-nowrap text-[0.8125rem] text-ink-muted">
                      {model.last_inferred_at === null ? "無" : formatTime(model.last_inferred_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
