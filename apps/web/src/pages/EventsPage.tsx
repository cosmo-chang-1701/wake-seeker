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
import { lastValidOffset, Pager } from "../components/Pager";
import { useDispositionChanges, useDispositions, useOpenEventRequest } from "../dispositions";
import { EVENT_STATUS_LABELS, EVENT_TYPE_LABELS, formatTime, isEventStatus } from "../labels";
import { StatusText } from "../components/StatusText";

/** 與 API 預設筆數相同（經驗值） */
const PAGE_SIZE = 200;

function isEventType(value: string): value is EventType {
  return Object.hasOwn(EVENT_TYPE_LABELS, value);
}

interface EventTableProps {
  events: EventSummary[];
  selectedId: string | null;
  onSelect: (eventId: string) => void;
  rowButtonRef: RefCallback<HTMLButtonElement>;
}

function EventTable({ events, selectedId, onSelect, rowButtonRef }: EventTableProps) {
  return (
    <table className="data-table">
      <thead>
        <tr>
          <th scope="col">類型</th>
          <th scope="col">狀態</th>
          <th scope="col">開始時間</th>
          <th scope="col">MMSI／感測站</th>
          <th scope="col" className="num-col">
            信心值
          </th>
          <th scope="col">有效性</th>
          <th scope="col">操作</th>
        </tr>
      </thead>
      <tbody>
        {events.map((event) => {
          const identity = event.mmsi ?? event.station_id;
          const scorePct =
            event.confidence === null
              ? null
              : Math.min(100, Math.max(0, Math.round(event.confidence * 100)));
          return (
            <tr key={event.event_id} aria-current={event.event_id === selectedId ? "true" : undefined}>
              <td className="whitespace-nowrap">
                <span className={`event-type-tag event-type-${event.event_type}`}>
                  {EVENT_TYPE_LABELS[event.event_type]}
                </span>
              </td>
              <td className="whitespace-nowrap">
                <span className={`status-badge status-${event.status}`}>
                  {EVENT_STATUS_LABELS[event.status]}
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
              <td className="num-col">
                {scorePct === null ? (
                  <span className="muted-value">{formatScore(event.confidence)}</span>
                ) : (
                  <span className="score-meter">
                    <span className="score-meter-track" aria-hidden="true">
                      <span className="score-meter-fill" style={{ width: `${scorePct}%` }} />
                    </span>
                    {formatScore(event.confidence)}
                  </span>
                )}
              </td>
              <td className="whitespace-nowrap">
                {event.is_current ? "有效" : <span className="event-stale-badge">已失效</span>}
              </td>
              <td className="whitespace-nowrap">
                <button
                  ref={rowButtonRef}
                  type="button"
                  className="btn btn-sm"
                  data-event-id={event.event_id}
                  aria-label={`檢視 ${EVENT_TYPE_LABELS[event.event_type]} 事件 ${event.event_id}`}
                  onClick={() => onSelect(event.event_id)}
                >
                  檢視
                </button>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

interface EventsPageProps {
  /** 由網址指定、開啟頁面時即檢視的事件 */
  initialEventId?: string;
  /** 由網址指定的狀態篩選 */
  initialStatus?: EventStatus;
}

export function EventsPage({ initialEventId, initialStatus }: EventsPageProps) {
  const [type, setType] = useState<EventType | "">("");
  const [status, setStatus] = useState<EventStatus | "">(initialStatus ?? "");
  const [includeSuperseded, setIncludeSuperseded] = useState(false);
  const [offset, setOffset] = useState(0);
  const [routedStatus, setRoutedStatus] = useState(initialStatus);
  // 清單筆數須與總覽卡片的數字一致，故一併清掉其他篩選。
  // 網址未指定狀態時不動篩選條件，從通知開啟事件才不會遺失
  if (routedStatus !== initialStatus) {
    setRoutedStatus(initialStatus);
    if (initialStatus !== undefined) {
      setStatus(initialStatus);
      setType("");
      setIncludeSuperseded(false);
      setOffset(0);
    }
  }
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
    limit: PAGE_SIZE,
    offset,
  };
  const { data, error, loading, reload } = useApiData(JSON.stringify(query), (signal) =>
    fetchEvents(query, signal),
  );
  useDispositionChanges(reload);
  // 處置或重跑後總數可能變少，停留在超出範圍的頁面會看似沒有資料
  if (data !== null && offset > 0 && offset >= data.total) {
    setOffset(lastValidOffset(data.total, PAGE_SIZE));
  }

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

  const listRef = useRef<HTMLElement>(null);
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

  const hasActiveFilters = type !== "" || status !== "" || includeSuperseded;

  return (
    <section className="space-y-4">
      <div className="page-header">
        <div className="min-w-0">
          <h2 className="page-title">事件清單</h2>
          <p className="page-subtitle">
            以下為系統提出的候選事件，處置結果一律由人員判定。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {/* 載入中不停用，鍵盤操作的焦點才不會遺失；重複點擊只會取消前一次請求 */}
          <button type="button" className="btn" onClick={reload}>
            重新載入
          </button>
        </div>
      </div>

      <div className="surface-panel flex flex-wrap items-center gap-x-5 gap-y-3 px-4 py-3">
        <label className="inline-flex items-center gap-2 whitespace-nowrap text-sm font-semibold text-ink-muted">
          <span>事件類型</span>
          <select
            className="field-control font-medium text-ink"
            value={type}
            onChange={(event) => {
              setType(isEventType(event.target.value) ? event.target.value : "");
              setOffset(0);
            }}
          >
            <option value="">全部</option>
            {Object.entries(EVENT_TYPE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="inline-flex items-center gap-2 whitespace-nowrap text-sm font-semibold text-ink-muted">
          <span>事件狀態</span>
          <select
            className="field-control font-medium text-ink"
            value={status}
            onChange={(event) => {
              setStatus(isEventStatus(event.target.value) ? event.target.value : "");
              setOffset(0);
            }}
          >
            <option value="">全部</option>
            {Object.entries(EVENT_STATUS_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="inline-flex cursor-pointer items-center gap-1.5 whitespace-nowrap text-sm font-medium text-ink">
          <input
            type="checkbox"
            checked={includeSuperseded}
            onChange={(event) => {
              setIncludeSuperseded(event.target.checked);
              setOffset(0);
            }}
          />
          顯示已失效事件
        </label>
        {hasActiveFilters && (
          <button
            type="button"
            className="btn btn-sm ml-auto"
            onClick={() => {
              setType("");
              setStatus("");
              setIncludeSuperseded(false);
              setOffset(0);
            }}
          >
            重設篩選
          </button>
        )}
      </div>

      <div className="flex flex-wrap items-start gap-4">
        <section
          ref={listRef}
          className="surface-panel min-w-0 flex-[1.35_1_36rem] overflow-x-auto px-4 py-3.5 focus:outline-none"
          aria-label="事件列表"
          tabIndex={-1}
        >
          <StatusText className="font-semibold tabular-nums">
            {loading && "事件清單載入中…"}
            {!loading &&
              data !== null &&
              (data.total > PAGE_SIZE
                ? `第 ${offset + 1}–${offset + data.items.length} 筆，共 ${data.total} 筆`
                : // 回應筆數與總數不一致時仍如實顯示兩者，避免誤以為清單完整
                  data.total > data.items.length
                  ? `顯示 ${data.items.length} 筆，共 ${data.total} 筆`
                  : `共 ${data.total} 筆`)}
          </StatusText>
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
          <Pager
            label="事件清單分頁"
            offset={offset}
            pageSize={PAGE_SIZE}
            total={data === null ? null : data.total}
            loading={loading}
            onChange={setOffset}
          />
        </section>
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
