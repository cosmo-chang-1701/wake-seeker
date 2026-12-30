import type { EventSummary, ItemList } from "../../api/types";
import { EVENT_TYPE_LABELS, formatTime } from "../../labels";

export function PendingEvents({ events }: { events: ItemList<EventSummary> }) {
  if (events.items.length === 0) {
    return <p className="empty-note">目前沒有待確認事件。</p>;
  }
  return (
    <>
      {events.total > events.items.length && (
        <p className="overview-pending-meta">
          顯示 {events.items.length} 筆，共 {events.total} 筆
        </p>
      )}
      <div className="table-scroll">
        <table className="data-table pending-table" aria-label="待處理事件">
          <thead>
            <tr>
              <th scope="col">類型</th>
              <th scope="col">開始時間</th>
              <th scope="col">MMSI／感測站</th>
              <th scope="col">操作</th>
            </tr>
          </thead>
          <tbody>
            {events.items.map((event) => (
              <tr key={event.event_id}>
                <td className="pending-type">{EVENT_TYPE_LABELS[event.event_type]}</td>
                <td className="pending-time">{formatTime(event.started_at)}</td>
                <td className="pending-subject">{event.mmsi ?? event.station_id ?? "無"}</td>
                <td className="pending-action">
                  <a
                    className="table-action-link"
                    href={`#/events/${event.event_id}`}
                    aria-label={`檢視 ${EVENT_TYPE_LABELS[event.event_type]} 事件 ${event.event_id}`}
                  >
                    檢視
                  </a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
