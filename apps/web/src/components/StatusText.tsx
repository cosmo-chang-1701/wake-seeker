import type { ReactNode } from "react";

/** 段落形式的常駐狀態列 */
export function StatusText({ className, children }: { className?: string; children: ReactNode }) {
  return (
    // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- <output> 是行內元素，改用後會失去 p[role="status"] 的樣式
    <p role="status" className={className}>
      {children}
    </p>
  );
}
