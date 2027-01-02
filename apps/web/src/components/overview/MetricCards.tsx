import type { DashboardSummary } from "../../api/types";

interface CardProps {
  href: string;
  label: string;
  value: string | number;
  note?: string;
  indicatorClass: string;
  accentClass?: string;
  valueClass?: string;
}

function Card({
  href,
  label,
  value,
  note,
  indicatorClass,
  accentClass = "border-t-transparent",
  valueClass = "text-ink",
}: CardProps) {
  return (
    <li className="flex min-w-0">
      <a
        href={href}
        className={`group flex w-full flex-col gap-1 border-t-[3px] px-5 py-4 text-ink no-underline transition-colors hover:bg-hull-wash hover:text-ink ${accentClass}`}
      >
        <span className="flex items-center gap-2 text-[0.8125rem] font-semibold text-ink-muted">
          <span
            className={`inline-block h-2 w-2 shrink-0 rounded-full ${indicatorClass}`}
            aria-hidden="true"
          />
          {label}
        </span>
        <strong
          className={`text-[2rem] leading-[1.12] font-bold tracking-[-0.025em] tabular-nums group-hover:text-channel-hover ${valueClass}`}
        >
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
  const hasPending = summary.events_pending > 0;
  const stationsDegraded = stations.total > 0 && stations.healthy < stations.total;
  const hasQuarantined = quality.quarantined > 0;

  return (
    /* 開放式水平儀表帶：僅於異常／待辦指標呈現語意頂線，無裝飾性彩條 */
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
        indicatorClass={hasPending ? "bg-type-dark-target" : "bg-rule-strong"}
        accentClass={hasPending ? "border-t-type-dark-target" : "border-t-transparent"}
      />
      <Card
        href="#/system"
        label="感測站健康"
        value={`${stations.healthy}／${stations.total}`}
        indicatorClass={stationsDegraded ? "bg-danger-border" : "bg-type-implausible-jump"}
        accentClass={stationsDegraded ? "border-t-danger-border" : "border-t-transparent"}
        valueClass={stationsDegraded ? "text-danger-ink" : "text-ink"}
      />
      {/* 沒有訊息時分數不存在，顯示 0% 會被誤讀為資料全部不合格 */}
      <Card
        href="#/pipeline"
        label="資料品質分數"
        value={quality.score === null ? "尚無資料" : `${(quality.score * 100).toFixed(2)}%`}
        note={`有效 ${quality.valid} 筆，隔離 ${quality.quarantined} 筆`}
        indicatorClass={hasQuarantined ? "bg-warning-border" : "bg-channel"}
      />
    </ul>
  );
}
