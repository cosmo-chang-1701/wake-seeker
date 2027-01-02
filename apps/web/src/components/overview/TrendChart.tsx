import { AxisBottom, AxisLeft } from "@visx/axis";
import { GridRows } from "@visx/grid";
import { Group } from "@visx/group";
import { scaleBand, scaleLinear } from "@visx/scale";
import { BarStack } from "@visx/shape";
import { useMemo } from "react";

import type { EventType, TrendBucket } from "../../api/types";
import { EVENT_TYPE_LABELS, formatTime } from "../../labels";
import { layoutTrend, TYPE_COLORS } from "./trend";

const WIDTH = 720;
const HEIGHT = 248;
const MARGIN = { top: 12, right: 24, bottom: 48, left: 48 };
const PLOT_WIDTH = WIDTH - MARGIN.left - MARGIN.right;
const PLOT_HEIGHT = HEIGHT - MARGIN.top - MARGIN.bottom;
/** 堆疊區段間的留白，讓相鄰類型不只靠顏色區分邊界 */
const SEGMENT_GAP = 1.5;
/** 時間軸最多標幾個刻度（經驗值：避免「HH:MM」標籤重疊） */
const MAX_HOUR_LABELS = 8;

const SWATCH_CLASSES: Record<EventType, string> = {
  dark_target: "bg-type-dark-target",
  ais_gap: "bg-type-ais-gap",
  implausible_jump: "bg-type-implausible-jump",
  station_degraded: "bg-type-station-degraded",
};

/** 取 formatTime 的時分部分，時區與其他畫面一致 */
function hourLabel(value: string): string {
  return formatTime(value).slice(11, 16);
}

export function TrendChart({ buckets }: { buckets: TrendBucket[] }) {
  const { types, totals, axisMax, ticks } = useMemo(
    () => layoutTrend(buckets, PLOT_HEIGHT),
    [buckets],
  );

  const xScale = useMemo(
    () =>
      scaleBand<string>({
        domain: buckets.map((bucket) => bucket.bucket_start),
        range: [0, PLOT_WIDTH],
        padding: 0.3,
      }),
    [buckets],
  );

  const yScale = useMemo(
    () =>
      scaleLinear<number>({
        domain: [0, axisMax],
        range: [PLOT_HEIGHT, 0],
      }),
    [axisMax],
  );

  if (types.length === 0) {
    return <p className="m-0 text-sm text-ink-muted">趨勢時段內沒有事件。</p>;
  }

  const labelEvery = Math.ceil(buckets.length / MAX_HOUR_LABELS);
  const xTickValues = buckets
    .filter((_, index) => index % labelEvery === 0)
    .map((bucket) => bucket.bucket_start);
  const summary = types.map((type) => `${EVENT_TYPE_LABELS[type]} ${totals[type]} 件`).join("、");
  const totalEvents = types.reduce((sum, type) => sum + (totals[type] ?? 0), 0);
  const peakBucket = buckets.reduce<{ time: string; count: number }>(
    (best, bucket) => {
      const count = types.reduce((sum, type) => sum + bucket.counts[type], 0);
      return count > best.count ? { time: hourLabel(bucket.bucket_start), count } : best;
    },
    { time: "", count: 0 },
  );

  return (
    <div className="flex flex-1 flex-col">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <ul
          className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1.5 p-0 text-[0.8125rem] text-ink-muted"
          aria-label="圖例"
        >
          {types.map((type) => (
            <li key={type} className="flex items-center gap-1.5 whitespace-nowrap">
              <span
                className={`inline-block h-3 w-3 shrink-0 rounded-[2px] ${SWATCH_CLASSES[type]}`}
                aria-hidden="true"
              />
              {EVENT_TYPE_LABELS[type]}
              <span className="font-semibold text-ink tabular-nums">{totals[type]}</span>
            </li>
          ))}
        </ul>
      </div>
      <div className="flex flex-1 items-center">
        <svg
          className="block w-full max-w-full fill-ink-muted text-xs tabular-nums"
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          role="img"
          aria-label={`事件趨勢堆疊長條圖，共 ${buckets.length} 個小時區間（UTC）：${summary}`}
        >
        <Group left={MARGIN.left} top={MARGIN.top}>
          <GridRows scale={yScale} width={PLOT_WIDTH} tickValues={ticks} stroke="#d8e2e8" />
          <AxisLeft
            scale={yScale}
            tickValues={ticks}
            tickFormat={(value) => String(Math.round(Number(value)))}
            hideAxisLine
            hideTicks
            tickLabelProps={{
              fill: "#4c6070",
              fontFamily: "inherit",
              fontSize: 12,
              textAnchor: "end",
              dx: -8,
              dy: 4,
            }}
          />
          <BarStack<TrendBucket, EventType>
            data={buckets}
            keys={types}
            x={(bucket) => bucket.bucket_start}
            value={(bucket, key) => bucket.counts[key]}
            xScale={xScale}
            yScale={yScale}
            color={(key) => TYPE_COLORS[key]}
          >
            {(barStacks) =>
              barStacks.map((barStack) =>
                barStack.bars
                  .filter((bar) => bar.bar.data.counts[bar.key] > 0)
                  .map((bar) => {
                    const count = bar.bar.data.counts[bar.key];
                    const height = Math.max(bar.height - SEGMENT_GAP, 1);
                    return (
                      <rect
                        key={`bar-stack-${barStack.index}-${bar.index}`}
                        x={bar.x}
                        y={bar.y}
                        width={bar.width}
                        height={height}
                        fill={bar.color}
                      >
                        <title>
                          {`${formatTime(bar.bar.data.bucket_start)} ${EVENT_TYPE_LABELS[bar.key]} ${count} 件`}
                        </title>
                      </rect>
                    );
                  }),
              )
            }
          </BarStack>
          <AxisBottom
            top={PLOT_HEIGHT}
            scale={xScale}
            tickValues={xTickValues}
            tickFormat={hourLabel}
            hideAxisLine
            hideTicks
            tickLabelProps={{
              fill: "#4c6070",
              fontFamily: "inherit",
              fontSize: 12,
              textAnchor: "middle",
              dy: 4,
            }}
          />
          <text x={PLOT_WIDTH / 2} y={PLOT_HEIGHT + 40} textAnchor="middle">
            時間（UTC）
          </text>
        </Group>
        <text
          transform={`translate(12 ${MARGIN.top + PLOT_HEIGHT / 2}) rotate(-90)`}
          textAnchor="middle"
        >
          事件數
        </text>
      </svg>
      </div>
      <dl className="m-0 mt-3 grid grid-cols-3 divide-x divide-rule-subtle rounded-[var(--radius-control)] border border-rule-subtle bg-hull-wash text-sm tabular-nums">
        <div className="px-3 py-2">
          <dt className="text-xs font-medium text-ink-muted">期間總件數</dt>
          <dd className="m-0 mt-0.5 text-base font-bold text-ink">{totalEvents}</dd>
        </div>
        <div className="px-3 py-2">
          <dt className="text-xs font-medium text-ink-muted">單小時高峰</dt>
          <dd className="m-0 mt-0.5 text-base font-bold text-ink">
            {peakBucket.count} 件
            {peakBucket.time !== "" && (
              <span className="ml-1.5 text-xs font-normal text-ink-muted">
                {peakBucket.time} UTC
              </span>
            )}
          </dd>
        </div>
        <div className="px-3 py-2">
          <dt className="text-xs font-medium text-ink-muted">觀測區間</dt>
          <dd className="m-0 mt-0.5 text-base font-bold text-ink">{buckets.length} 小時</dd>
        </div>
      </dl>
      <details className="mt-3">
        <summary>以表格檢視趨勢數據</summary>
        <div className="mt-1.5 overflow-x-auto">
          <table className="data-table">
            <caption>各小時事件數</caption>
            <thead>
              <tr>
                <th scope="col">時段開始</th>
                {types.map((type) => (
                  <th key={type} scope="col" className="num-col">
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
                    <td key={type} className="num-col">
                      {bucket.counts[type]}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
