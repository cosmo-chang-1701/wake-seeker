import type { DashboardSummary } from "../../api/types";

interface CardProps {
  href: string;
  label: string;
  value: string | number;
  note?: string;
  indicatorClass: string;
}

function Card({ href, label, value, note, indicatorClass }: CardProps) {
  return (
    <li className="flex min-w-0">
      <a
        href={href}
        className="group flex w-full flex-col gap-1 px-5 py-4 text-ink no-underline transition-colors hover:bg-hull-wash hover:text-ink"
      >
        <span className="flex items-center gap-2 text-[0.8125rem] font-semibold text-ink-muted">
          <span
            className={`inline-block h-2 w-2 shrink-0 rounded-full ${indicatorClass}`}
            aria-hidden="true"
          />
          {label}
        </span>
        <strong className="text-[2rem] leading-[1.12] font-bold tracking-[-0.025em] text-ink tabular-nums group-hover:text-channel-hover">
          {value}
        </strong>
        {note !== undefined && (
          <small className="mt-0.5 text-[0.8125rem] text-ink-muted tabular-nums">{note}</small>
        )}
      </a>
    </li>
  );
}

export function MetricCards({ summary }: { summary: DashboardSummary }) {
  const { quality, stations } = summary;
  return (
    /* 開放式水平儀表帶：以細線分隔四項指標，避免四張重複圓角彩條卡片 */
    <ul className="m-0 grid list-none grid-cols-1 divide-y divide-rule overflow-hidden rounded-[var(--radius-frame)] border border-rule bg-hull p-0 sm:grid-cols-2 xl:grid-cols-4 xl:divide-x xl:divide-y-0">
      <Card
        href="#/map"
        label="監測船舶數"
        value={summary.vessels_total}
        indicatorClass="bg-type-ais-gap"
      />
      <Card
        href="#/events?status=pending"
        label="待確認事件"
        value={summary.events_pending}
        indicatorClass="bg-type-dark-target"
      />
      <Card
        href="#/system"
        label="感測站健康"
        value={`${stations.healthy}／${stations.total}`}
        indicatorClass="bg-type-implausible-jump"
      />
      {/* 沒有訊息時分數不存在，顯示 0% 會被誤讀為資料全部不合格 */}
      <Card
        href="#/pipeline"
        label="資料品質分數"
        value={quality.score === null ? "尚無資料" : `${(quality.score * 100).toFixed(2)}%`}
        note={`有效 ${quality.valid} 筆，隔離 ${quality.quarantined} 筆`}
        indicatorClass="bg-channel"
      />
    </ul>
  );
}
