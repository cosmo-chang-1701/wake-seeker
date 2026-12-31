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
  // oxlint-disable-next-line react/set-state-in-effect -- 表單可能掛載時就有結果，延後一次 render 填入才會被讀出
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
    <section>
      <h4 className="mt-5 mb-2 border-t border-rule-subtle pt-3.5 text-sm font-bold text-ink">
        人工處置
      </h4>
      {/* live region 必須先存在於畫面，之後填入的訊息才會被讀出 */}
      {/* oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- <output> 是行內片語元素，不能容納段落，樣式也以 role 選取 */}
      <div role="status">
        {shown !== null && (
          <p
            className={`feedback-banner ${
              shown.kind === "success" ? "feedback-success" : "feedback-error"
            }`}
          >
            {describeOutcome(shown, "form")}
          </p>
        )}
      </div>
      {isCurrent ? (
        <form
          ref={handoff}
          onSubmit={submit}
          className="rounded-[var(--radius-control)] border border-rule bg-hull-wash p-3.5"
        >
          {/* 以 aria-disabled 與 readOnly 取代 disabled，送出中鍵盤焦點才不會遺失 */}
          <fieldset className="m-0 flex flex-wrap gap-x-3 gap-y-2 border-none p-0">
            <legend className="mb-2 text-[0.8125rem] font-semibold text-ink-muted">
              處置結果
            </legend>
            {outcomes.map((option) => (
              <label
                key={option}
                ref={handoff}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-[var(--radius-control)] border border-rule-strong bg-hull px-3 py-1.5 text-sm font-medium text-ink transition-colors hover:border-channel has-[input:checked]:border-channel has-[input:checked]:bg-channel-soft has-[input:checked]:font-semibold has-[input:checked]:text-channel-hover"
              >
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
          <label className="mt-3 flex flex-col gap-1.5 text-sm font-semibold text-ink-muted">
            備註（最多 {NOTE_MAX_LENGTH} 字）
            <textarea
              className="field-control w-full resize-y font-normal text-ink"
              value={note}
              maxLength={NOTE_MAX_LENGTH}
              rows={3}
              readOnly={disabled}
              aria-disabled={disabled}
              onChange={(event) => onNoteChange(event.target.value)}
            />
          </label>
          <p className="my-2.5 text-[0.8125rem] text-ink-muted">
            將以{ROLE_LABELS[role]}身分記錄（示範角色）
          </p>
          <button
            type="submit"
            className="btn btn-primary"
            aria-disabled={selected === null || disabled}
          >
            {sending ? "送出中…" : "送出處置"}
          </button>
        </form>
      ) : (
        <p className="m-0 text-sm text-ink-muted">
          此事件已失效（資料重新處理後已不再成立），僅供查閱，無法處置。
        </p>
      )}
    </section>
  );
}
