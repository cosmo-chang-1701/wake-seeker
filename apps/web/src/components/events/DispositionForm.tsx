import { useRef, useState, type FormEvent } from "react";

import { ApiError, submitDisposition } from "../../api/client";
import type { DispositionStatus, EventStatus } from "../../api/types";
import { EVENT_STATUS_LABELS, ROLE_LABELS } from "../../labels";
import { useRole } from "../../role";

const OUTCOMES: DispositionStatus[] = ["confirmed", "false_positive", "monitoring"];
/** 與後端 DispositionRequest 的備註上限一致 */
const NOTE_MAX_LENGTH = 1000;

interface Feedback {
  tone: "success" | "error";
  text: string;
}

interface DispositionFormProps {
  eventId: string;
  status: EventStatus;
  isCurrent: boolean;
  /** 明細重新載入中；此時畫面上的狀態可能過期，不可送出 */
  refreshing: boolean;
  onSubmitted: () => void;
  onStale: () => void;
}

export function DispositionForm({
  eventId,
  status,
  isCurrent,
  refreshing,
  onSubmitted,
  onStale,
}: DispositionFormProps) {
  const { role } = useRole();
  const [choice, setChoice] = useState<DispositionStatus | null>(null);
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  // state 要到下次 render 才更新，擋連點需要同步的旗標
  const inFlight = useRef(false);

  // 不改變狀態的處置會被 API 拒絕，故目前狀態不列入選項
  const outcomes = OUTCOMES.filter((outcome) => outcome !== status);
  const selected = choice !== null && choice !== status ? choice : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (selected === null || inFlight.current || refreshing) {
      return;
    }
    inFlight.current = true;
    setSending(true);
    setFeedback(null);
    try {
      await submitDisposition(eventId, {
        status: selected,
        expected_status: status,
        operator_role: role,
        note,
      });
      setChoice(null);
      setNote("");
      setFeedback({ tone: "success", text: `已記錄處置：${EVENT_STATUS_LABELS[selected]}。` });
      onSubmitted();
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "event_status_conflict") {
        // 狀態已不同，需由人員看過新狀態後重新選擇；備註保留
        setChoice(null);
        setFeedback({
          tone: "error",
          text: "此事件的狀態已被他人變更，本次處置未寫入。正在重新載入最新狀態，請確認後再送出；備註已保留。",
        });
        onStale();
      } else if (
        cause instanceof ApiError &&
        (cause.code === "network_error" || cause.code === "invalid_response")
      ) {
        // 沒有可解讀的回應時，伺服器可能已經寫入，不可斷言失敗
        setFeedback({
          tone: "error",
          text: `無法確認處置是否已寫入：${cause.message}正在重新載入最新狀態，請查看稽核軌跡後再決定是否重送；輸入已保留。`,
        });
        onStale();
      } else {
        const message = cause instanceof ApiError ? cause.message : "發生未預期的錯誤。";
        setFeedback({ tone: "error", text: `處置送出失敗：${message}` });
        if (cause instanceof ApiError && cause.code === "event_not_current") {
          onStale();
        }
      }
    } finally {
      inFlight.current = false;
      setSending(false);
    }
  }

  return (
    <section className="event-disposition">
      <h4>人工處置</h4>
      {/* live region 必須先存在於畫面，之後填入的訊息才會被讀出 */}
      <div role="status">
        {feedback !== null && (
          <p className={`event-feedback event-feedback-${feedback.tone}`}>
            {feedback.tone === "success" ? "成功：" : "注意："}
            {feedback.text}
          </p>
        )}
      </div>
      {isCurrent ? (
        <form onSubmit={submit}>
          <fieldset disabled={sending}>
            <legend>處置結果</legend>
            {outcomes.map((outcome) => (
              <label key={outcome}>
                <input
                  type="radio"
                  name="disposition-outcome"
                  value={outcome}
                  checked={selected === outcome}
                  onChange={() => setChoice(outcome)}
                />
                {EVENT_STATUS_LABELS[outcome]}
              </label>
            ))}
          </fieldset>
          <label className="event-note">
            備註（最多 {NOTE_MAX_LENGTH} 字）
            <textarea
              value={note}
              maxLength={NOTE_MAX_LENGTH}
              rows={3}
              disabled={sending}
              onChange={(event) => setNote(event.target.value)}
            />
          </label>
          <p>將以{ROLE_LABELS[role]}身分記錄（示範角色）</p>
          <button type="submit" disabled={selected === null || sending || refreshing}>
            {sending ? "送出中…" : "送出處置"}
          </button>
        </form>
      ) : (
        <p>此事件已失效（資料重新處理後已不再成立），僅供查閱，無法處置。</p>
      )}
    </section>
  );
}
