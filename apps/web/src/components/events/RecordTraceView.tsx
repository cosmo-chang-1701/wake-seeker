import type { RecordTrace } from "../../api/types";
import { formatNumber, formatOptionalTime, formatPosition, MISSING } from "./format";

const SOURCE_LABELS: Record<RecordTrace["source"], string> = {
  ais: "AIS",
  rf: "RF",
  heartbeat: "心跳",
};

export function RecordTraceView({ title, trace }: { title: string; trace: RecordTrace }) {
  return (
    <details className="mt-2.5">
      <summary>
        {title}：{trace.raw_id}
      </summary>
      <dl className="dossier-facts mt-1.5">
        <dt>raw_id</dt>
        <dd>{trace.raw_id}</dd>
        <dt>批次</dt>
        <dd>{trace.batch_id}</dd>
        <dt>來源</dt>
        <dd>{SOURCE_LABELS[trace.source]}</dd>
        <dt>感測站</dt>
        <dd>{trace.station_id ?? MISSING}</dd>
        <dt>接收時間</dt>
        <dd>{formatOptionalTime(trace.received_at)}</dd>
        <dt>回報時間</dt>
        <dd>{formatOptionalTime(trace.reported_time)}</dd>
        <dt>校正後事件時間</dt>
        <dd>{formatOptionalTime(trace.event_time)}</dd>
        <dt>時鐘偏移（已扣除）</dt>
        <dd>{formatNumber(trace.clock_offset_ms, "ms")}</dd>
        <dt>補傳</dt>
        <dd>{trace.late_arrival ? "是" : "否"}</dd>
        <dt>位置</dt>
        <dd>{formatPosition(trace.lat, trace.lon)}</dd>
        <dt>位置不確定範圍</dt>
        <dd>{formatNumber(trace.position_uncertainty_m, "公尺")}</dd>
        <dt>內容雜湊</dt>
        <dd>{trace.content_hash}</dd>
      </dl>
      {/* 原文一律以文字節點呈現，訊息內容不得被當成標記解讀 */}
      <details className="mt-2">
        <summary>正規化欄位</summary>
        <pre className="mt-1.5 rounded-[var(--radius-control)] border border-rule bg-hull-wash px-3 py-2.5 whitespace-pre-wrap [overflow-wrap:anywhere]">
          {trace.normalized_json}
        </pre>
      </details>
      <details className="mt-2">
        <summary>原始訊息原文</summary>
        <pre className="mt-1.5 rounded-[var(--radius-control)] border border-rule bg-hull-wash px-3 py-2.5 whitespace-pre-wrap [overflow-wrap:anywhere]">
          {trace.raw_payload}
        </pre>
      </details>
    </details>
  );
}
