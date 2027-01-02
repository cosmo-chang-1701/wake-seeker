import type { EventSummary, ItemList } from "../../api/types";
import { EVENT_TYPE_LABELS, formatTime } from "../../labels";

export function PendingEvents({ events }: { events: ItemList<EventSummary> }) {
  if (events.items.length === 0) {
    return <p className="empty-note">目前沒有待確認事件。</p>;
  }
  return (
    <>
      {events.total > events.items.length && (
        <p className="-mt-1 mb-2.5 text-[0.8125rem] text-ink-muted tabular-nums">
          顯示 {events.items.length} 筆，共 {events.total} 筆
        </p>
      )}
      <div className="overflow-x-auto">
        <table className="data-table" aria-label="待處理事件">
          <thead>
            <tr>
              <th scope="col">類型</th>
              <th scope="col">開始時間</th>
              <th scope="col">MMSI／感測站</th>
              <th scope="col">操作</th>
            </tr>
          </thead>
          <tbody>
            {events.items.map((event) => {
              const identity = event.mmsi ?? event.station_id;
              return (
                <tr key={event.event_id}>
                  <td className="whitespace-nowrap">
                    <span className={`event-type-tag event-type-${event.event_type}`}>
                      {EVENT_TYPE_LABELS[event.event_type]}
                    </span>
                  </td>
                  <td className="whitespace-nowrap text-[0.8125rem] text-ink-muted">
                    {formatTime(event.started_at)}
                  </td>
                  <td
                    className={
                      identity === null
                        ? "whitespace-nowrap text-[0.8125rem] muted-value"
                        : "whitespace-nowrap font-mono text-[0.8125rem]"
                    }
                  >
                    {identity ?? "無"}
                  </td>
                  <td className="whitespace-nowrap">
                    <a
                      className="btn-link"
                      href={`#/events/${event.event_id}`}
                      aria-label={`檢視 ${EVENT_TYPE_LABELS[event.event_type]} 事件 ${event.event_id}`}
                    >
                      檢視
                    </a>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
