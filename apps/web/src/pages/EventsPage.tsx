import { useCallback, useEffect, useRef, useState } from "react";

import { fetchEvents } from "../api/client";
import type { EventQuery, EventStatus, EventSummary, EventType } from "../api/types";
import { useApiData } from "../api/useApiData";
import { EventDetailPanel } from "../components/events/EventDetailPanel";
import { formatScore } from "../components/events/format";
import { useDispositionChanges, useDispositions, useOpenEventRequest } from "../dispositions";
import { EVENT_STATUS_LABELS, EVENT_TYPE_LABELS, formatTime } from "../labels";

function isEventType(value: string): value is EventType {
  return Object.hasOwn(EVENT_TYPE_LABELS, value);
}

function isEventStatus(value: string): value is EventStatus {
  return Object.hasOwn(EVENT_STATUS_LABELS, value);
}

interface EventTableProps {
  events: EventSummary[];
  selectedId: string | null;
  onSelect: (eventId: string) => void;
}

function EventTable({ events, selectedId, onSelect }: EventTableProps) {
  return (
    <table className="event-table">
      <thead>
        <tr>
          <th scope="col">類型</th>
          <th scope="col">狀態</th>
          <th scope="col">開始時間</th>
          <th scope="col">MMSI／感測站</th>
          <th scope="col">信心值</th>
          <th scope="col">有效性</th>
          <th scope="col">操作</th>
        </tr>
      </thead>
      <tbody>
        {events.map((event) => (
          <tr key={event.event_id} aria-current={event.event_id === selectedId ? "true" : undefined}>
            <td>{EVENT_TYPE_LABELS[event.event_type]}</td>
            <td>{EVENT_STATUS_LABELS[event.status]}</td>
            <td>{formatTime(event.started_at)}</td>
            <td>{event.mmsi ?? event.station_id ?? "無"}</td>
            <td>{formatScore(event.confidence)}</td>
            <td>{event.is_current ? "有效" : <span className="event-stale">已失效</span>}</td>
            <td>
              <button
                type="button"
                aria-label={`檢視 ${EVENT_TYPE_LABELS[event.event_type]} 事件 ${event.event_id}`}
                onClick={() => onSelect(event.event_id)}
              >
                檢視
              </button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

interface EventsPageProps {
  /** 由網址指定、開啟頁面時即檢視的事件 */
  initialEventId?: string;
}

export function EventsPage({ initialEventId }: EventsPageProps) {
  const [type, setType] = useState<EventType | "">("");
  const [status, setStatus] = useState<EventStatus | "">("");
  const [includeSuperseded, setIncludeSuperseded] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(initialEventId ?? null);
  const [routedId, setRoutedId] = useState(initialEventId);
  // 網址指定的事件改變時才覆寫選取；在 render 中調整而非重新掛載，篩選條件才不會遺失
  if (routedId !== initialEventId) {
    setRoutedId(initialEventId);
    setSelectedId(initialEventId ?? null);
  }

  const query: EventQuery = {
    type: type === "" ? undefined : type,
    status: status === "" ? undefined : status,
    include_superseded: includeSuperseded ? true : undefined,
  };
  const { data, error, loading, reload } = useApiData(JSON.stringify(query), (signal) =>
    fetchEvents(query, signal),
  );
  useDispositionChanges(reload);

  const { takeOpenRequest } = useDispositions();
  const panelRef = useRef<HTMLElement>(null);
  // 重複啟動同一則通知時選取不變，需另以次數觸發移動焦點
  const [openCount, setOpenCount] = useState(0);
  const openFromNotice = useCallback((eventId: string) => {
    setSelectedId(eventId);
    setOpenCount((previous) => previous + 1);
  }, []);
  useOpenEventRequest(openFromNotice);
  useEffect(() => {
    if (selectedId !== null && takeOpenRequest(selectedId)) {
      panelRef.current?.focus();
    }
  }, [selectedId, openCount, takeOpenRequest]);

  return (
    <section>
      <h2>事件清單</h2>
      <p>以下為系統提出的候選事件，處置結果一律由人員判定。</p>
      <div className="events-filters">
        <label>
          事件類型{" "}
          <select
            value={type}
            onChange={(event) =>
              setType(isEventType(event.target.value) ? event.target.value : "")
            }
          >
            <option value="">全部</option>
            {Object.entries(EVENT_TYPE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          事件狀態{" "}
          <select
            value={status}
            onChange={(event) =>
              setStatus(isEventStatus(event.target.value) ? event.target.value : "")
            }
          >
            <option value="">全部</option>
            {Object.entries(EVENT_STATUS_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={includeSuperseded}
            onChange={(event) => setIncludeSuperseded(event.target.checked)}
          />
          顯示已失效事件
        </label>
        <button type="button" onClick={reload} disabled={loading}>
          重新載入
        </button>
      </div>

      <div className="events-layout">
        <div className="events-list">
          <p role="status">
            {loading && "事件清單載入中…"}
            {!loading &&
              data !== null &&
              (data.total > data.items.length
                ? `顯示 ${data.items.length} 筆，共 ${data.total} 筆`
                : `共 ${data.total} 筆`)}
          </p>
          {error !== null && <p role="alert">無法載入事件清單：{error.message}</p>}
          {data !== null && data.items.length === 0 && (
            <p>目前沒有符合條件的事件。若尚未匯入資料，請先匯入資料批次並執行管線。</p>
          )}
          {data !== null && data.items.length > 0 && (
            <EventTable events={data.items} selectedId={selectedId} onSelect={setSelectedId} />
          )}
        </div>
        {selectedId !== null && (
          <EventDetailPanel
            ref={panelRef}
            eventId={selectedId}
            onClose={() => setSelectedId(null)}
          />
        )}
      </div>
    </section>
  );
}
