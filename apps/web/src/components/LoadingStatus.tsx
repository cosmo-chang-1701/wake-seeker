import { useEffect, useState } from "react";
import { StatusText } from "./StatusText";

/**
 * 載入中的狀態列。所在區塊以事件或批次為 key，切換時整個重新掛載；
 * 掛載後的下一次 render 才填入文字，live region 先以空白存在，文字才會被讀出
 */
export function LoadingStatus({ loading, text }: { loading: boolean; text: string }) {
  const [mounted, setMounted] = useState(false);
  // oxlint-disable-next-line react/set-state-in-effect -- live region 須先以空白存在，下一次 render 才填字才會被讀出
  useEffect(() => setMounted(true), []);
  // 只延後填入；載入完成時立即清空
  return <StatusText>{mounted && loading && text}</StatusText>;
}
