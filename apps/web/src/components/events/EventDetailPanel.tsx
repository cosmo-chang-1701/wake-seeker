import { fetchEventDetail } from "../../api/client";
import type { DispositionRecord, EventDetail, TrackFragmentPoint } from "../../api/types";
import { useApiData } from "../../api/useApiData";
import { EVENT_STATUS_LABELS, EVENT_TYPE_LABELS, formatTime, ROLE_LABELS } from "../../labels";
import { CorrelationEvidenceView } from "./CorrelationEvidenceView";
import { DispositionForm } from "./DispositionForm";
import { EventTypeDetails } from "./EventTypeDetails";
import { formatNumber, formatPosition, formatScore, MISSING } from "./format";
import "./events.css";

interface EventDetailPanelProps {
  eventId: string;
  /** Called after a disposition succeeded, so the parent can refresh its list. */
  onDisposed: () => void;
  onClose: () => void;
}

function Summary({ detail }: { detail: EventDetail }) {
  return (
    <dl className="event-facts">
      <dt>事件編號</dt>
      <dd>{detail.event_id}</dd>
      <dt>類型</dt>
      <dd>{EVENT_TYPE_LABELS[detail.event_type]}</dd>
      <dt>狀態</dt>
      <dd>{EVENT_STATUS_LABELS[detail.status]}</dd>
      <dt>有效性</dt>
      <dd>{detail.is_current ? "有效" : "已失效"}</dd>
      <dt>開始時間</dt>
      <dd>{formatTime(detail.started_at)}</dd>
      <dt>結束時間</dt>
      <dd>{formatTime(detail.ended_at)}</dd>
      <dt>偵測時間</dt>
      <dd>{formatTime(detail.detected_at)}</dd>
      {/* 感測站事件與船舶無關，以感測站欄取代 MMSI */}
      {detail.station_id === null ? (
        <>
          <dt>MMSI</dt>
          <dd>{detail.mmsi ?? MISSING}</dd>
        </>
      ) : (
        <>
          <dt>感測站</dt>
          <dd>{detail.station_id}</dd>
        </>
      )}
      <dt>位置</dt>
      <dd>{formatPosition(detail.lat, detail.lon)}</dd>
      <dt>位置不確定範圍</dt>
      <dd>{formatNumber(detail.position_uncertainty_m, "公尺")}</dd>
      <dt>信心值</dt>
      <dd>{formatScore(detail.confidence)}</dd>
    </dl>
  );
}

function TrackFragment({ points }: { points: TrackFragmentPoint[] }) {
  if (points.length === 0) {
    return <p>沒有相關的 AIS 軌跡片段。</p>;
  }
  return (
    <table className="event-table">
      <caption>事件前後的 AIS 定位</caption>
      <thead>
        <tr>
          <th scope="col">前後</th>
          <th scope="col">時間</th>
          <th scope="col">位置</th>
          <th scope="col">航速</th>
          <th scope="col">航向</th>
          <th scope="col">raw_id</th>
        </tr>
      </thead>
      <tbody>
        {points.map((point) => (
          <tr key={point.raw_id}>
            <td>{point.side === "before" ? "事件前" : "事件後"}</td>
            <td>{formatTime(point.event_time)}</td>
            <td>{formatPosition(point.lat, point.lon)}</td>
            <td>{formatNumber(point.sog, "節")}</td>
            <td>{formatNumber(point.cog, "度")}</td>
            <td>{point.raw_id}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function AuditTrail({ records }: { records: DispositionRecord[] }) {
  if (records.length === 0) {
    return <p>尚無處置紀錄。</p>;
  }
  return (
    <table className="event-table">
      <caption>處置紀錄（新到舊）</caption>
      <thead>
        <tr>
          <th scope="col">時間</th>
          <th scope="col">角色</th>
          <th scope="col">狀態變更</th>
          <th scope="col">備註</th>
        </tr>
      </thead>
      <tbody>
        {records.map((record) => (
          <tr key={record.disposition_id}>
            <td>{formatTime(record.disposed_at)}</td>
            <td>{ROLE_LABELS[record.operator_role]}</td>
            <td>
              {EVENT_STATUS_LABELS[record.previous_status]} → {EVENT_STATUS_LABELS[record.new_status]}
            </td>
            <td className="event-note-text">{record.note === "" ? MISSING : record.note}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function EventDetailPanel({ eventId, onDisposed, onClose }: EventDetailPanelProps) {
  const { data, error, loading, reload } = useApiData(eventId, (signal) =>
    fetchEventDetail(eventId, signal),
  );

  return (
    <section className="event-panel" aria-label="事件明細">
      <header className="event-panel-header">
        <h3>事件明細</h3>
        <button type="button" onClick={onClose}>
          關閉明細
        </button>
      </header>
      {loading && <p role="status">事件明細載入中…</p>}
      {error !== null && (
        <div role="alert">
          <p>無法載入事件明細：{error.message}</p>
          <button type="button" onClick={reload}>
            重試
          </button>
        </div>
      )}
      {data !== null && (
        <>
          <Summary detail={data} />
          <h4>判定依據</h4>
          <EventTypeDetails details={data.details} />
          <h4>證據鏈</h4>
          {data.correlations.length === 0 && <p>沒有關聯紀錄。</p>}
          {data.correlations.map((correlation) => (
            <CorrelationEvidenceView key={correlation.correlation_id} correlation={correlation} />
          ))}
          {/* 感測站事件與船舶無關，顯示空的 AIS 軌跡會讓人誤以為缺資料 */}
          {data.event_type !== "station_degraded" && (
            <>
              <h4>AIS 軌跡片段</h4>
              <TrackFragment points={data.track_fragment} />
            </>
          )}
          {/* 以事件編號為 key，切換事件時不可沿用上一筆的輸入 */}
          <DispositionForm
            key={data.event_id}
            eventId={data.event_id}
            status={data.status}
            isCurrent={data.is_current}
            refreshing={loading}
            onSubmitted={() => {
              reload();
              onDisposed();
            }}
            onStale={reload}
          />
          <h4>稽核軌跡</h4>
          <AuditTrail records={data.dispositions} />
        </>
      )}
    </section>
  );
}
