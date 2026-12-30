import type { TrendBucket } from "../../api/types";
import { EVENT_TYPE_LABELS, formatTime } from "../../labels";
import { layoutTrend, TYPE_COLORS } from "./trend";

const WIDTH = 720;
const HEIGHT = 240;
const MARGIN = { top: 10, right: 24, bottom: 40, left: 44 };
const PLOT_WIDTH = WIDTH - MARGIN.left - MARGIN.right;
const PLOT_HEIGHT = HEIGHT - MARGIN.top - MARGIN.bottom;
/** 堆疊區段間的留白，讓相鄰類型不只靠顏色區分邊界 */
const SEGMENT_GAP = 1.5;
/** 時間軸最多標幾個刻度（經驗值：避免「HH:MM」標籤重疊） */
const MAX_HOUR_LABELS = 8;

/** 取 formatTime 的時分部分，時區與其他畫面一致 */
function hourLabel(value: string): string {
  return formatTime(value).slice(11, 16);
}

export function TrendChart({ buckets }: { buckets: TrendBucket[] }) {
  const { types, totals, axisMax, ticks, bars } = layoutTrend(buckets, PLOT_HEIGHT);
  if (types.length === 0) {
    return <p>趨勢時段內沒有事件。</p>;
  }

  const slot = PLOT_WIDTH / buckets.length;
  const labelEvery = Math.ceil(buckets.length / MAX_HOUR_LABELS);
  const summary = types.map((type) => `${EVENT_TYPE_LABELS[type]} ${totals[type]} 件`).join("、");

  return (
    <>
      <ul className="trend-legend" aria-label="圖例">
        {types.map((type) => (
          <li key={type}>
            <span className={`trend-swatch trend-swatch-${type}`} aria-hidden="true" />
            {EVENT_TYPE_LABELS[type]}
          </li>
        ))}
      </ul>
      <svg
        className="trend-chart"
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label={`事件趨勢堆疊長條圖，共 ${buckets.length} 個小時區間（UTC）：${summary}`}
      >
        <g transform={`translate(${MARGIN.left} ${MARGIN.top})`}>
          {ticks.map((tick) => {
            const y = PLOT_HEIGHT - (tick / axisMax) * PLOT_HEIGHT;
            return (
              <g key={tick}>
                <line className="trend-grid" x1={0} x2={PLOT_WIDTH} y1={y} y2={y} />
                <text x={-6} y={y} textAnchor="end" dominantBaseline="middle">
                  {tick}
                </text>
              </g>
            );
          })}
          {buckets.map((bucket, index) => (
            <g key={bucket.bucket_start}>
              {bars[index]?.map((segment) => (
                <rect
                  key={segment.type}
                  x={index * slot + slot * 0.15}
                  y={segment.y}
                  width={slot * 0.7}
                  height={Math.max(segment.height - SEGMENT_GAP, 1)}
                  fill={TYPE_COLORS[segment.type]}
                >
                  <title>
                    {`${formatTime(bucket.bucket_start)} ${EVENT_TYPE_LABELS[segment.type]} ${segment.count} 件`}
                  </title>
                </rect>
              ))}
              {index % labelEvery === 0 && (
                <text x={index * slot + slot / 2} y={PLOT_HEIGHT + 16} textAnchor="middle">
                  {hourLabel(bucket.bucket_start)}
                </text>
              )}
            </g>
          ))}
          <text x={PLOT_WIDTH / 2} y={PLOT_HEIGHT + 34} textAnchor="middle">
            時間（UTC）
          </text>
        </g>
        <text transform={`translate(12 ${MARGIN.top + PLOT_HEIGHT / 2}) rotate(-90)`} textAnchor="middle">
          事件數
        </text>
      </svg>
      <details>
        <summary>以表格檢視趨勢數據</summary>
        <div className="table-scroll">
          <table className="data-table">
            <caption>各小時事件數</caption>
            <thead>
              <tr>
                <th scope="col">時段開始</th>
                {types.map((type) => (
                  <th key={type} scope="col">
                    {EVENT_TYPE_LABELS[type]}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {buckets.map((bucket) => (
                <tr key={bucket.bucket_start}>
                  <th scope="row">{formatTime(bucket.bucket_start)}</th>
                  {types.map((type) => (
                    <td key={type}>{bucket.counts[type]}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </>
  );
}
