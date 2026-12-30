import { useEffect, useState } from "react";

/**
 * 載入中的狀態列。所在區塊以事件或批次為 key，切換時整個重新掛載；
 * 掛載後的下一次 render 才填入文字，live region 先以空白存在，文字才會被讀出
 */
export function LoadingStatus({ loading, text }: { loading: boolean; text: string }) {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  // 只延後填入；載入完成時立即清空
  return <p role="status">{mounted && loading && text}</p>;
}
