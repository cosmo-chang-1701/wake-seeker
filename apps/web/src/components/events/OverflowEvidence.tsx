/** 事件明細因回應上限而未附上的內容：其餘關聯紀錄、其餘佐證與較舊的證據快照 */

import {
  memo,
  useCallback,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefCallback,
} from "react";

import {
  ApiError,
  fetchEventCorrelations,
  fetchEventDisposition,
  fetchEventEvidence,
} from "../../api/client";
import type {
  CorrelationEvidence,
  DispositionRecord,
  EventDetails,
  VersionedItemList,
} from "../../api/types";
import { formatTime } from "../../labels";
import { CorrelationEvidenceView } from "./CorrelationEvidenceView";
import { EventTypeDetails } from "./EventTypeDetails";
import { StatusText } from "../StatusText";

interface FollowUpState<T> {
  source: object;
  value: T;
  loading: boolean;
  error: string | null;
}

/**
 * 附掛在某一版明細上的後續讀取。source 為該版明細內的物件：切換事件或明細重新載入即換新，
 * 先前載入的內容隨之清空、進行中的請求取消，不同事件或版本的資料才不會混在一起。
 * paused 改變時同樣取消進行中的請求
 */
function useFollowUp<T>(source: object, empty: T, paused = false) {
  const initial: FollowUpState<T> = { source, value: empty, loading: false, error: null };
  const [state, setState] = useState(initial);
  // 在 render 期間就清掉舊版內容，畫面上不會短暫併列兩版資料
  if (state.source !== source) {
    setState(initial);
  }
  const inFlight = useRef<AbortController | null>(null);

  // 用 layout effect 讓清除在 commit 內完成：passive effect 排在 commit 之後，
  // 期間的點擊所發出的新請求會被舊版的清除函式取消
  useLayoutEffect(
    () => () => {
      if (inFlight.current !== null) {
        inFlight.current.abort();
        inFlight.current = null;
        setState((previous) => ({ ...previous, loading: false }));
      }
    },
    [source, paused],
  );

  function load(request: (signal: AbortSignal) => Promise<T>) {
    // state 要到下次 render 才更新，擋連點需要同步的旗標
    if (inFlight.current !== null) {
      return;
    }
    const controller = new AbortController();
    inFlight.current = controller;
    setState((previous) => ({ ...previous, loading: true, error: null }));
    request(controller.signal).then(
      (value) => {
        if (!controller.signal.aborted) {
          inFlight.current = null;
          setState({ source, value, loading: false, error: null });
        }
      },
      (cause: unknown) => {
        if (!controller.signal.aborted) {
          inFlight.current = null;
          const error =
            cause instanceof ApiError ? cause.message : "資料載入時發生未預期的錯誤。";
          setState((previous) => ({ ...previous, loading: false, error }));
        }
      },
    );
  }

  const { value, loading, error } = state.source === source ? state : initial;
  return { value, loading, error, load };
}

/**
 * 焦點所在的元素即將移出畫面時（按鈕隨內容載齊而移除，或重新載入清掉先前取得的內容），
 * 改交給外層容器；容器也一併移除時交給事件明細，鍵盤使用者才不會落到 body
 */
export function useFocusHandoff() {
  const box = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLElement | null>(null);
  // 參照須固定，否則每次 render 都會重新掛接而誤搬焦點
  const handoff = useCallback(
    (element: HTMLElement | null) => () => {
      if (element?.contains(document.activeElement)) {
        panel.current = element.closest<HTMLElement>(".event-panel");
      }
    },
    [],
  );
  // 元素移除當下還看不出容器是否保留，故等畫面更新完才移動焦點
  useLayoutEffect(() => {
    if (panel.current !== null) {
      (box.current ?? panel.current).focus();
      panel.current = null;
    }
  });
  return { box, handoff };
}

/** 畫面上的明細是否為現行版本；重新載入中或重載失敗時，取得的下一頁可能屬於另一版資料 */
export type DetailFreshness = "ready" | "loading" | "failed";

const PAUSE_REASONS: Record<Exclude<DetailFreshness, "ready">, string> = {
  loading: "明細重新載入中，完成前暫停載入。",
  failed: "明細重新載入失敗，請先重試載入明細。",
};

interface PagedListProps<T> {
  label: string;
  /** 排序等補充說明 */
  note?: string;
  /** 明細回應附上的第一頁 */
  initial: T[];
  total: number;
  /** 明細的資料版本 */
  version: number;
  itemKey: (item: T) => string;
  fetchPage: (offset: number, signal: AbortSignal) => Promise<VersionedItemList<T>>;
  detail: DetailFreshness;
  onReload: () => void;
  /** handoff 掛在可能含焦點的項目上 */
  children: (items: T[], handoff: RefCallback<HTMLElement>) => ReactNode;
}

function PagedList<T>({
  label,
  note = "",
  initial,
  total,
  version,
  itemKey,
  fetchPage,
  detail,
  onReload,
  children,
}: PagedListProps<T>) {
  const { value, loading, error, load } = useFollowUp<{ rest: T[]; outdated: boolean }>(
    initial,
    { rest: [], outdated: false },
    detail !== "ready",
  );
  const { box, handoff } = useFocusHandoff();
  const reasonId = useId();
  const { rest, outdated } = value;
  const items = [...initial, ...rest];
  // 「重新載入明細」只在重新載入進行中暫停；重載失敗時它就是重試
  const blocked = outdated ? detail === "loading" : loading || detail !== "ready";
  const pauseReason = outdated || detail === "ready" ? null : PAUSE_REASONS[detail];

  function loadMore() {
    load(async (signal) => {
      const page = await fetchPage(items.length, signal);
      const known = new Set(items.map(itemKey));
      // 版本或總數不符、重複或提早沒有資料，代表明細載入後資料已重新處理，不可接在舊版之後
      const changed =
        page.data_version !== version ||
        page.total !== total ||
        page.items.length === 0 ||
        page.items.some((item) => known.has(itemKey(item)));
      return changed
        ? { rest, outdated: true }
        : { rest: [...rest, ...page.items], outdated: false };
    });
  }

  let action = `載入更多${label}`;
  if (outdated) {
    action = detail === "loading" ? "重新載入中…" : "重新載入明細";
  } else if (loading) {
    action = "載入中…";
  } else if (error !== null) {
    action = `重試載入${label}`;
  }

  return (
    <>
      {children(items, handoff)}
      {total > initial.length && (
        <div
          ref={box}
          className="event-more mt-2 space-y-1.5 text-sm"
          // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- 這裡不是表單欄位組，改用 <fieldset> 會改變版面與語意
          role="group"
          aria-label={`${label}載入進度`}
          tabIndex={-1}
        >
          <StatusText>
            {label}：已載入 {items.length}／共 {total} 筆{note}。
          </StatusText>
          {error !== null && (
            <p role="alert">
              無法載入更多{label}：{error}
            </p>
          )}
          {outdated && <p role="alert">資料在明細載入後已變動，請重新載入明細。</p>}
          {items.length < total && (
            <>
              {pauseReason !== null && <p id={reasonId}>{pauseReason}</p>}
              {/* 以 aria-disabled 取代 disabled，載入期間鍵盤焦點才不會遺失 */}
              <button
                ref={handoff}
                type="button"
                className="btn"
                aria-disabled={blocked}
                aria-describedby={pauseReason === null ? undefined : reasonId}
                onClick={() => {
                  if (blocked) {
                    return;
                  }
                  if (outdated) {
                    onReload();
                  } else {
                    loadMore();
                  }
                }}
              >
                {action}
              </button>
            </>
          )}
        </div>
      )}
    </>
  );
}

interface OverflowProps {
  eventId: string;
  version: number;
  detail: DetailFreshness;
  onReload: () => void;
}

/** 每筆含兩份原文；接上新頁時，已畫出的紀錄不需重繪 */
const Correlation = memo(CorrelationEvidenceView);

export function PagedCorrelations({
  eventId,
  correlations,
  total,
  ...rest
}: OverflowProps & { correlations: CorrelationEvidence[]; total: number }) {
  return (
    <PagedList
      {...rest}
      label="關聯紀錄"
      note="（事件主體優先，其餘依時間由早到晚）"
      initial={correlations}
      total={total}
      itemKey={(correlation) => correlation.correlation_id}
      fetchPage={(offset, signal) => fetchEventCorrelations(eventId, offset, signal)}
    >
      {(items, handoff) =>
        items.map((correlation) => (
          <div key={correlation.correlation_id} ref={handoff}>
            <Correlation correlation={correlation} />
          </div>
        ))
      }
    </PagedList>
  );
}

export function PagedGapDetails({
  eventId,
  details,
  ...rest
}: OverflowProps & { details: Extract<EventDetails, { kind: "ais_gap" }> }) {
  return (
    <PagedList
      {...rest}
      label="佐證"
      initial={details.evidence}
      total={details.evidence_total}
      itemKey={(item) => item.raw_id}
      fetchPage={(offset, signal) => fetchEventEvidence(eventId, offset, signal)}
    >
      {(evidence) => <EventTypeDetails details={{ ...details, evidence }} />}
    </PagedList>
  );
}

export function EvidenceSnapshot({ json, open }: { json: string; open?: boolean }) {
  // 快照隨關聯筆數成長，不必每次重繪都重新解析
  const formatted = useMemo(() => JSON.stringify(JSON.parse(json), null, 2), [json]);
  return (
    <details className="mt-2" open={open}>
      <summary>處置當下的證據快照</summary>
      {/* 縮排僅供閱讀，儲存與回傳的原文不變；內容寬度不參與表格欄寬計算 */}
      <pre className="mt-1.5 max-h-96 overflow-auto rounded-[var(--radius-control)] border border-rule bg-hull px-3 py-2.5 whitespace-pre-wrap [contain:inline-size] [overflow-wrap:anywhere]">
        {formatted}
      </pre>
    </details>
  );
}

export function OmittedSnapshot({ record }: { record: DispositionRecord }) {
  const { value, loading, error, load } = useFollowUp<string | null>(record, null);
  const { box, handoff } = useFocusHandoff();
  // 一個事件可能有多筆省略快照，名稱須帶處置時間才分得出來
  const disposed = `${formatTime(record.disposed_at)} 的處置`;

  let action = "載入快照";
  if (loading) {
    action = "載入中…";
  } else if (error !== null) {
    action = "重試載入快照";
  }
  let progress = "";
  if (loading) {
    progress = "證據快照載入中…";
  } else if (value !== null) {
    progress = "已載入證據快照。";
  }

  return (
    <div
      ref={box}
      className="event-more mt-2 space-y-1.5"
      // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- 這裡不是表單欄位組，改用 <fieldset> 會改變版面與語意
      role="group"
      aria-label={`較舊處置的快照（${disposed}）`}
      tabIndex={-1}
    >
      {value === null && <p className="m-0">較舊處置的證據快照未隨明細回傳。</p>}
      {/* live region 須持續存在，之後填入的訊息才會被讀出 */}
      <StatusText>{progress}</StatusText>
      {value !== null ? (
        <div ref={handoff}>
          <EvidenceSnapshot json={value} open />
        </div>
      ) : (
        <>
          {error !== null && <p role="alert">無法載入證據快照：{error}</p>}
          <button
            ref={handoff}
            type="button"
            className="btn"
            aria-label={`${action}（${disposed}）`}
            aria-disabled={loading}
            onClick={() =>
              load(async (signal) => {
                const { event_id, disposition_id } = record;
                const full = await fetchEventDisposition(event_id, disposition_id, signal);
                return full.evidence_json;
              })
            }
          >
            {action}
          </button>
        </>
      )}
    </div>
  );
}
