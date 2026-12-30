import type { DashboardSummary } from "../../api/types";

interface CardProps {
  href: string;
  label: string;
  value: string | number;
  note?: string;
  tone: "vessels" | "pending" | "stations" | "quality";
}

function Card({ href, label, value, note, tone }: CardProps) {
  return (
    <li className={`metric-card metric-card-${tone}`}>
      <a href={href}>
        <span className="metric-card-label">{label}</span>
        <strong className="metric-card-value">{value}</strong>
        {note !== undefined && <small className="metric-card-note">{note}</small>}
      </a>
    </li>
  );
}

export function MetricCards({ summary }: { summary: DashboardSummary }) {
  const { quality, stations } = summary;
  return (
    <ul className="metric-cards">
      <Card href="#/map" label="監測船舶數" value={summary.vessels_total} tone="vessels" />
      <Card href="#/events" label="待確認事件" value={summary.events_pending} tone="pending" />
      <Card
        href="#/system"
        label="感測站健康"
        value={`${stations.healthy}／${stations.total}`}
        tone="stations"
      />
      {/* 沒有訊息時分數不存在，顯示 0% 會被誤讀為資料全部不合格 */}
      <Card
        href="#/pipeline"
        label="資料品質分數"
        value={quality.score === null ? "尚無資料" : `${(quality.score * 100).toFixed(2)}%`}
        note={`有效 ${quality.valid} 筆，隔離 ${quality.quarantined} 筆`}
        tone="quality"
      />
    </ul>
  );
}
