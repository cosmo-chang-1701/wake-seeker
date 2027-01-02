/** 總筆數下最後一個有效頁的位移；沒有資料時為第一頁 */
export function lastValidOffset(total: number, pageSize: number): number {
  return Math.max(0, Math.ceil(total / pageSize) - 1) * pageSize;
}

interface PagerProps {
  /** 群組名稱；同一頁面有多個分頁列時靠它區分 */
  label: string;
  /** 須為 pageSize 的整數倍，否則頁次會出現小數 */
  offset: number;
  pageSize: number;
  /** 尚未取得時為 null，此時無法判斷是否有下一頁 */
  total: number | null;
  loading: boolean;
  onChange: (offset: number) => void;
}

/**
 * 只有一頁時整個不顯示。限制：若焦點在分頁按鈕上而分頁列因總數變少而隱藏，焦點會落到 body
 */
export function Pager({ label, offset, pageSize, total, loading, onChange }: PagerProps) {
  if (offset === 0 && total !== null && total <= pageSize) {
    return null;
  }
  const atStart = loading || offset === 0;
  const atEnd = loading || total === null || offset + pageSize >= total;

  // 換頁載入中保留按鈕且只標 aria-disabled，鍵盤操作的焦點才不會遺失
  return (
    <div
      // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- 這裡不是表單欄位組，改用 <fieldset> 會改變版面與語意
      role="group"
      aria-label={label}
      className="mt-3 flex items-center gap-3 text-sm tabular-nums"
    >
      <button
        type="button"
        className="btn"
        aria-disabled={atStart}
        onClick={() => {
          if (!atStart) {
            onChange(offset - pageSize);
          }
        }}
      >
        上一頁
      </button>
      <span>第 {offset / pageSize + 1} 頁</span>
      <button
        type="button"
        className="btn"
        aria-disabled={atEnd}
        onClick={() => {
          if (!atEnd) {
            onChange(offset + pageSize);
          }
        }}
      >
        下一頁
      </button>
    </div>
  );
}
