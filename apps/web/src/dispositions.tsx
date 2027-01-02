import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
  type RefObject,
} from "react";

import { ApiError, isResultUnknown, submitDisposition } from "./api/client";
import type { DispositionRequest } from "./api/types";
import { EVENT_STATUS_LABELS } from "./labels";

export interface DispositionOutcome {
  eventId: string;
  request: DispositionRequest;
  kind: "success" | "conflict" | "not_current" | "unknown" | "failed";
  /** 錯誤訊息；成功時為空字串 */
  message: string;
}

/** 單純失敗代表沒有寫入；其餘結果下，畫面上的事件狀態可能已經過期 */
export function mayHaveChanged(outcome: DispositionOutcome): boolean {
  return outcome.kind !== "failed";
}

/** 結果呈現的位置：表單、通知，或明細載入失敗的錯誤區塊 */
export type OutcomeSurface = "form" | "notice" | "load_error";

/** 各位置畫面上可做的下一步不同；只有表單仍在時才能宣稱輸入保留 */
const CONFLICT_NEXT_STEP: Record<OutcomeSurface, string> = {
  form: "正在重新載入最新狀態，請確認後再送出；備註已保留。",
  notice: "請開啟事件確認最新狀態。",
  load_error: "請按「重試」載入最新狀態。",
};
const UNKNOWN_NEXT_STEP: Record<OutcomeSurface, string> = {
  form: "正在重新載入最新狀態，請查看稽核軌跡後再決定是否重送；輸入已保留。",
  notice: "請開啟事件查看稽核軌跡後再決定是否重送。",
  load_error: "請按「重試」載入稽核軌跡後再決定是否重送。",
};

export function describeOutcome(
  { kind, request, message }: DispositionOutcome,
  surface: OutcomeSurface,
): string {
  switch (kind) {
    case "success":
      return `成功：已記錄處置：${EVENT_STATUS_LABELS[request.status]}。`;
    case "conflict":
      // 衝突的來源也可能是操作員自己先前結果不明的那次寫入，不可斷言是他人
      return `注意：此事件的狀態已變更（可能是他人處置，或先前送出的處置其實已寫入），本次處置未寫入。${CONFLICT_NEXT_STEP[surface]}`;
    case "unknown": {
      // 後端訊息不一定帶句號，後面還要接下一句
      const sentence = message.endsWith("。") ? message : `${message}。`;
      return `注意：無法確認處置是否已寫入：${sentence}${UNKNOWN_NEXT_STEP[surface]}`;
    }
    case "not_current":
    case "failed":
      return `注意：處置送出失敗：${message}`;
  }
}

async function send(eventId: string, request: DispositionRequest): Promise<DispositionOutcome> {
  try {
    await submitDisposition(eventId, request);
    return { eventId, request, kind: "success", message: "" };
  } catch (cause) {
    // 非預期的例外無從得知請求走到哪一步，不可斷言失敗
    if (!(cause instanceof ApiError)) {
      return { eventId, request, kind: "unknown", message: "發生未預期的錯誤。" };
    }
    let kind: DispositionOutcome["kind"] = "failed";
    if (cause.code === "event_status_conflict") {
      kind = "conflict";
    } else if (cause.code === "event_not_current") {
      kind = "not_current";
    } else if (isResultUnknown(cause) || cause.code === "internal_error") {
      // 後端的 500 可能發生在寫入 commit 之後；重送處置有風險，故比其他操作從嚴
      kind = "unknown";
    }
    return { eventId, request, kind, message: cause.message };
  }
}

interface ResultReceiver {
  eventId: string;
  receive: (outcome: DispositionOutcome) => void;
}

interface Listeners {
  results: Set<ResultReceiver>;
  changes: Set<() => void>;
  opens: Set<(eventId: string) => void>;
}

interface Notice extends DispositionOutcome {
  noticeId: number;
}

interface DispositionContextValue {
  /** 送出中的處置，以事件編號為鍵 */
  pending: ReadonlyMap<string, DispositionRequest>;
  submit: (eventId: string, request: DispositionRequest) => void;
  notices: Notice[];
  notify: (outcome: DispositionOutcome) => void;
  dismiss: (noticeId: number) => void;
  /** 通知被啟動時呼叫 */
  requestOpen: (eventId: string) => void;
  /** 指定事件有尚未處理的開啟要求時回傳 true，並清除該要求 */
  takeOpenRequest: (eventId: string) => boolean;
  listeners: Listeners;
}

const DispositionContext = createContext<DispositionContextValue | null>(null);

/** 送出狀態放在頁面之上：切換事件或頁面時表單會卸載，結果仍須有人接收 */
export function DispositionProvider({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState<ReadonlyMap<string, DispositionRequest>>(new Map());
  const [notices, setNotices] = useState<Notice[]>([]);
  const [listeners] = useState<Listeners>(() => ({
    results: new Set(),
    changes: new Set(),
    opens: new Set(),
  }));
  // state 要到下次 render 才更新，擋連點需要同步的旗標
  const inFlight = useRef(new Set<string>());
  const lastNoticeId = useRef(0);
  // 通知可能在其他頁面啟動，事件頁掛載後才能處理，故要求須暫存
  const openRequest = useRef<string | null>(null);

  const requestOpen = useCallback(
    (eventId: string) => {
      openRequest.current = eventId;
      listeners.opens.forEach((onOpen) => onOpen(eventId));
    },
    [listeners],
  );

  const takeOpenRequest = useCallback((eventId: string) => {
    if (openRequest.current !== eventId) {
      return false;
    }
    openRequest.current = null;
    return true;
  }, []);

  // 送出中離開或重新整理，結果就再也收不到
  const hasPending = pending.size > 0;
  useEffect(() => {
    if (!hasPending) {
      return;
    }
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [hasPending]);

  const notify = useCallback((outcome: DispositionOutcome) => {
    lastNoticeId.current += 1;
    const notice = { ...outcome, noticeId: lastNoticeId.current };
    setNotices((previous) => [...previous, notice]);
  }, []);

  const dismiss = useCallback((noticeId: number) => {
    setNotices((previous) => previous.filter((notice) => notice.noticeId !== noticeId));
  }, []);

  const submit = useCallback(
    async (eventId: string, request: DispositionRequest) => {
      if (inFlight.current.has(eventId)) {
        return;
      }
      inFlight.current.add(eventId);
      setPending((previous) => new Map(previous).set(eventId, request));

      const outcome = await send(eventId, request);

      // 解除送出中與重新載入須在同一批更新，表單才不會短暫以舊狀態開放送出
      inFlight.current.delete(eventId);
      setPending((previous) => {
        const next = new Map(previous);
        next.delete(eventId);
        return next;
      });
      if (mayHaveChanged(outcome)) {
        listeners.changes.forEach((onChange) => onChange());
      }
      const receivers = [...listeners.results].filter((item) => item.eventId === eventId);
      if (receivers.length === 0) {
        notify(outcome);
      } else {
        receivers.forEach((item) => item.receive(outcome));
      }
    },
    [listeners, notify],
  );

  const value = useMemo(
    () => ({
      pending,
      submit,
      notices,
      notify,
      dismiss,
      requestOpen,
      takeOpenRequest,
      listeners,
    }),
    [pending, submit, notices, notify, dismiss, requestOpen, takeOpenRequest, listeners],
  );
  return <DispositionContext.Provider value={value}>{children}</DispositionContext.Provider>;
}

export function useDispositions(): DispositionContextValue {
  const value = useContext(DispositionContext);
  if (value === null) {
    throw new Error("useDispositions 必須在 DispositionProvider 內使用");
  }
  return value;
}

/** 接收指定事件的處置結果；掛載期間的結果不另發通知。receive 的參照須固定 */
export function useDispositionResult(
  eventId: string,
  receive: (outcome: DispositionOutcome) => void,
): void {
  const { listeners } = useDispositions();
  useEffect(() => {
    const receiver = { eventId, receive };
    listeners.results.add(receiver);
    return () => {
      listeners.results.delete(receiver);
    };
  }, [listeners, eventId, receive]);
}

/** 任一事件的資料可能已改變時呼叫，供清單與地圖重新載入。onChange 的參照須固定 */
export function useDispositionChanges(onChange: () => void): void {
  const { listeners } = useDispositions();
  useEffect(() => {
    listeners.changes.add(onChange);
    return () => {
      listeners.changes.delete(onChange);
    };
  }, [listeners, onChange]);
}

/** 通知被啟動時呼叫。onOpen 的參照須固定 */
export function useOpenEventRequest(onOpen: (eventId: string) => void): void {
  const { listeners } = useDispositions();
  useEffect(() => {
    listeners.opens.add(onOpen);
    return () => {
      listeners.opens.delete(onOpen);
    };
  }, [listeners, onOpen]);
}

interface DispositionNoticesProps {
  /** 關閉最後一則通知後接手焦點的元素 */
  fallbackRef: RefObject<HTMLElement | null>;
}

export function DispositionNotices({ fallbackRef }: DispositionNoticesProps) {
  const { notices, dismiss, requestOpen } = useDispositions();

  function open(event: MouseEvent, eventId: string) {
    // 開新分頁等操作不應改變目前畫面
    const modified = event.ctrlKey || event.metaKey || event.shiftKey || event.altKey;
    if (event.button !== 0 || modified) {
      return;
    }
    // 網址已是該事件時不會觸發 hashchange，需另外要求開啟
    requestOpen(eventId);
  }

  function close(button: HTMLElement, noticeId: number) {
    const item = button.closest("p");
    const neighbour = item?.nextElementSibling ?? item?.previousElementSibling;
    // 按鈕隨即消失，先移走焦點才不會落到 body
    (neighbour?.querySelector("a") ?? fallbackRef.current)?.focus();
    dismiss(noticeId);
  }

  return (
    // live region 必須先存在於畫面；aria-atomic 設為 false，新增通知時才不會重讀全部
    <div
      className="sticky bottom-0 z-15 mr-4 ml-auto max-h-[40vh] w-fit max-w-[min(26rem,calc(100%-2rem))] overflow-y-auto sm:mr-6 lg:mr-8"
      // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- <output> 是行內片語元素，不能容納段落，樣式也以 role 選取
      role="status"
      aria-label="處置結果通知"
      aria-atomic="false"
    >
      {notices.map((notice) => (
        <p
          key={notice.noticeId}
          className={`disposition-notice mb-3 flex flex-col items-start gap-1.5 rounded-[var(--radius-frame)] border border-l-4 border-rule-strong bg-hull px-3.5 py-3 text-sm [overflow-wrap:anywhere] ${
            notice.kind === "success"
              ? "border-l-success-border"
              : "border-l-danger-border"
          }`}
        >
          <a
            className="font-bold"
            href={`#/events/${notice.eventId}`}
            onClick={(event) => open(event, notice.eventId)}
          >
            事件 {notice.eventId}
          </a>
          <span>{describeOutcome(notice, "notice")}</span>
          <button
            type="button"
            className="btn"
            aria-label={`關閉事件 ${notice.eventId} 的通知`}
            onClick={(event) => close(event.currentTarget, notice.noticeId)}
          >
            關閉
          </button>
        </p>
      ))}
    </div>
  );
}
