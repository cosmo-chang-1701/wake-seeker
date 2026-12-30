interface SectionErrorProps {
  /** 載入失敗的內容名稱；按鈕名稱帶上它，多個區塊同時失敗時才分得出是哪一個 */
  subject: string;
  message: string;
  onRetry: () => void;
}

export function SectionError({ subject, message, onRetry }: SectionErrorProps) {
  return (
    <div role="alert">
      <p>
        無法載入{subject}：{message}
      </p>
      <button
        type="button"
        className="btn"
        onClick={(event) => {
          // 按鈕隨即消失，先把焦點移到所屬區塊（須可聚焦）才不會落到 body
          event.currentTarget.closest("section")?.focus();
          onRetry();
        }}
      >
        重試{subject}
      </button>
    </div>
  );
}
