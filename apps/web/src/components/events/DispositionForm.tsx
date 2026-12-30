import { useEffect, useState, type FormEvent } from "react";

import type { DispositionRequest, DispositionStatus, EventStatus } from "../../api/types";
import { describeOutcome, type DispositionOutcome } from "../../dispositions";
import { EVENT_STATUS_LABELS, ROLE_LABELS } from "../../labels";
import { useRole } from "../../role";
import { useFocusHandoff } from "./OverflowEvidence";

const OUTCOMES: DispositionStatus[] = ["confirmed", "false_positive", "monitoring"];
/** 與後端 DispositionRequest 的備註上限一致 */
const NOTE_MAX_LENGTH = 1000;

interface DispositionFormProps {
  status: EventStatus;
  isCurrent: boolean;
  /** 本事件有處置正在送出（可能是關閉前的表單送出的） */
  sending: boolean;
  /** 明細重新載入中或重載失敗；此時畫面上的狀態可能過期，不可送出 */
  stale: boolean;
  outcome: DispositionOutcome | null;
  choice: DispositionStatus | null;
  note: string;
  onChoiceChange: (choice: DispositionStatus) => void;
  onNoteChange: (note: string) => void;
  onSubmit: (request: DispositionRequest) => void;
}

export function DispositionForm({
  status,
  isCurrent,
  sending,
  stale,
  outcome,
  choice,
  note,
  onChoiceChange,
  onNoteChange,
  onSubmit,
}: DispositionFormProps) {
  const { role } = useRole();
  // 重新開啟的表單可能一掛載就已有結果；live region 必須先存在，故下一次 render 才填入
  const [shown, setShown] = useState<DispositionOutcome | null>(null);
  useEffect(() => setShown(outcome), [outcome]);
  const disabled = sending || stale;
  // 處置成功或衝突後，目前狀態的選項會移除，事件失效時整個表單收起；焦點在其中時交給事件明細
  const { handoff } = useFocusHandoff();

  // 不改變狀態的處置會被 API 拒絕，故目前狀態不列入選項
  const outcomes = OUTCOMES.filter((option) => option !== status);
  const selected = choice !== null && choice !== status ? choice : null;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (selected === null || disabled) {
      return;
    }
    onSubmit({ status: selected, expected_status: status, operator_role: role, note });
  }

  return (
    <section className="event-disposition">
      <h4>人工處置</h4>
      {/* live region 必須先存在於畫面，之後填入的訊息才會被讀出 */}
      <div role="status">
        {shown !== null && (
          <p
            className={`event-feedback event-feedback-${
              shown.kind === "success" ? "success" : "error"
            }`}
          >
            {describeOutcome(shown, "form")}
          </p>
        )}
      </div>
      {isCurrent ? (
        <form ref={handoff} onSubmit={submit}>
          {/* 以 aria-disabled 與 readOnly 取代 disabled，送出中鍵盤焦點才不會遺失 */}
          <fieldset>
            <legend>處置結果</legend>
            {outcomes.map((option) => (
              <label key={option} ref={handoff}>
                <input
                  type="radio"
                  name="disposition-outcome"
                  value={option}
                  checked={selected === option}
                  aria-disabled={disabled}
                  onChange={() => {
                    // 受控元件：不回報變更，React 即還原原本的選取
                    if (!disabled) {
                      onChoiceChange(option);
                    }
                  }}
                />
                {EVENT_STATUS_LABELS[option]}
              </label>
            ))}
          </fieldset>
          <label className="event-note">
            備註（最多 {NOTE_MAX_LENGTH} 字）
            <textarea
              value={note}
              maxLength={NOTE_MAX_LENGTH}
              rows={3}
              readOnly={disabled}
              aria-disabled={disabled}
              onChange={(event) => onNoteChange(event.target.value)}
            />
          </label>
          <p className="event-disposition-role">將以{ROLE_LABELS[role]}身分記錄（示範角色）</p>
          <button
            type="submit"
            className="button-primary"
            aria-disabled={selected === null || disabled}
          >
            {sending ? "送出中…" : "送出處置"}
          </button>
        </form>
      ) : (
        <p>此事件已失效（資料重新處理後已不再成立），僅供查閱，無法處置。</p>
      )}
    </section>
  );
}
