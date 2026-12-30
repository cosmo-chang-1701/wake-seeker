import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type RefCallback,
} from "react";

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
  rowButtonRef: RefCallback<HTMLButtonElement>;
}

function EventTable({ events, selectedId, onSelect, rowButtonRef }: EventTableProps) {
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
            <td className="event-col-nowrap">
              <span className={`event-type-tag event-type-${event.event_type}`}>
                {EVENT_TYPE_LABELS[event.event_type]}
              </span>
            </td>
            <td className="event-col-nowrap">
              <span className={`event-status-badge event-status-${event.status}`}>
                {EVENT_STATUS_LABELS[event.status]}
              </span>
            </td>
            <td className="event-col-time">{formatTime(event.started_at)}</td>
            <td className="event-col-mono">{event.mmsi ?? event.station_id ?? "無"}</td>
            <td className="event-col-score">{formatScore(event.confidence)}</td>
            <td className="event-col-nowrap">
              {event.is_current ? "有效" : <span className="event-stale">已失效</span>}
            </td>
            <td className="event-col-action">
              <button
                ref={rowButtonRef}
                type="button"
                data-event-id={event.event_id}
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
  const panelRef = useRef<HTMLElement | null>(null);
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

  // 只有按下「檢視」才移動焦點；由網址開啟時不搶走使用者目前的位置。
  // 以次數觸發，重選同一列時焦點仍會移到明細
  const [viewCount, setViewCount] = useState(0);
  function view(eventId: string) {
    setSelectedId(eventId);
    setViewCount((previous) => previous + 1);
  }
  useEffect(() => {
    if (viewCount > 0) {
      panelRef.current?.focus();
    }
  }, [viewCount]);

  const listRef = useRef<HTMLDivElement>(null);
  const focusRowOrList = useCallback((eventId: string | null) => {
    const buttons = listRef.current?.querySelectorAll<HTMLButtonElement>("button[data-event-id]");
    const row = Array.from(buttons ?? []).find((button) => button.dataset.eventId === eventId);
    // 該列已不在清單時退到清單本身
    (row ?? listRef.current)?.focus();
  }, []);

  // ref 的清除函式在元素移出畫面前執行，此時才看得出焦點是否即將隨它消失。
  // ref callback 的參照須固定，否則每次 render 都會重新掛接而誤搬焦點
  const rowButtonRef = useCallback((button: HTMLButtonElement | null) => {
    return () => {
      if (document.activeElement === button) {
        listRef.current?.focus();
      }
    };
  }, []);

  // 瀏覽器上一頁等由網址關閉明細的情況，焦點原本在明細內時比照「關閉明細」處理。
  // ref 清除時只記錄、不搬焦點：StrictMode 會在明細仍在畫面上時模擬一次清除
  const panelHadFocus = useRef(false);
  const attachPanel = useCallback((panel: HTMLElement | null) => {
    panelRef.current = panel;
    return () => {
      panelRef.current = null;
      panelHadFocus.current = panel?.contains(document.activeElement) ?? false;
    };
  }, []);
  // 明細移除時 selectedId 已是 null，另記下原本顯示的事件
  const shownIdRef = useRef(selectedId);
  useLayoutEffect(() => {
    if (selectedId !== null) {
      shownIdRef.current = selectedId;
    } else if (panelHadFocus.current) {
      panelHadFocus.current = false;
      focusRowOrList(shownIdRef.current);
    }
  }, [selectedId, focusRowOrList]);

  function closePanel() {
    // 有些瀏覽器點按鈕不移動焦點，故按下關閉時一律移回清單
    focusRowOrList(selectedId);
    setSelectedId(null);
  }

  return (
    <section className="events-page">
      <div className="page-header">
        <div className="page-header-text">
          <h2>事件清單</h2>
          <p className="page-subtitle">以下為系統提出的候選事件，處置結果一律由人員判定。</p>
        </div>
        <div className="page-actions">
          {/* 載入中不停用，鍵盤操作的焦點才不會遺失；重複點擊只會取消前一次請求 */}
          <button type="button" onClick={reload}>
            重新載入
          </button>
        </div>
      </div>

      <div className="events-filters">
        <label className="filter-field">
          <span>事件類型</span>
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
        <label className="filter-field">
          <span>事件狀態</span>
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
        <label className="filter-checkbox">
          <input
            type="checkbox"
            checked={includeSuperseded}
            onChange={(event) => setIncludeSuperseded(event.target.checked)}
          />
          顯示已失效事件
        </label>
      </div>

      <div className="events-layout">
        <div
          ref={listRef}
          className="events-list surface-card"
          role="region"
          aria-label="事件列表"
          tabIndex={-1}
        >
          <p role="status">
            {loading && "事件清單載入中…"}
            {!loading &&
              data !== null &&
              (data.total > data.items.length
                ? `顯示 ${data.items.length} 筆，共 ${data.total} 筆`
                : `共 ${data.total} 筆`)}
          </p>
          {error !== null && (
            <p role="alert">
              無法載入事件清單：{error.message}
              {data !== null && <span> 以下為上次成功載入的資料。</span>}
            </p>
          )}
          {data !== null && data.items.length === 0 && (
            <p className="empty-note">目前沒有符合條件的事件。若尚未匯入資料，請先匯入資料批次並執行管線。</p>
          )}
          {data !== null && data.items.length > 0 && (
            <EventTable
              events={data.items}
              selectedId={selectedId}
              onSelect={view}
              rowButtonRef={rowButtonRef}
            />
          )}
        </div>
        {selectedId !== null && (
          <EventDetailPanel
            ref={attachPanel}
            eventId={selectedId}
            onClose={closePanel}
          />
        )}
      </div>
    </section>
  );
}
