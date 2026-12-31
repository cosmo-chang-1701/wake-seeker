import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "./client";

export interface ApiData<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  /** 目前 data 所屬請求的送出時間（用戶端時鐘，毫秒）；沒有 data 時為 null */
  requestedAt: number | null;
  reload: () => void;
}

interface State<T> {
  key: string;
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  requestedAt: number | null;
}

function initialState<T>(key: string): State<T> {
  return { key, data: null, error: null, loading: true, requestedAt: null };
}

function toApiError(cause: unknown): ApiError {
  return cause instanceof ApiError
    ? cause
    : new ApiError(0, "unknown_error", "資料載入時發生未預期的錯誤。");
}

/** key 代表查詢條件：key 改變才視為另一份資料，load 本身每次 render 更換不會重抓 */
export function useApiData<T>(key: string, load: (signal: AbortSignal) => Promise<T>): ApiData<T> {
  const [state, setState] = useState<State<T>>(() => initialState<T>(key));
  const [attempt, setAttempt] = useState(0);
  const loadRef = useRef(load);

  // 在 render 期間就清掉舊 key 的資料，避免畫面短暫顯示不屬於目前條件的內容
  if (state.key !== key) {
    setState(initialState<T>(key));
  }

  useEffect(() => {
    loadRef.current = load;
  });

  useEffect(() => {
    const controller = new AbortController();
    // 記送出而非收到的時間：資料的新舊只能保證不早於送出當下
    const sentAt = Date.now();
    loadRef.current(controller.signal).then(
      (data) => {
        // 已取消代表有更新的請求或元件已卸載，舊回應不得覆蓋
        if (!controller.signal.aborted) {
          const requestedAt = data === null ? null : sentAt;
          setState({ key, data, error: null, loading: false, requestedAt });
        }
      },
      (cause: unknown) => {
        if (!controller.signal.aborted) {
          setState((previous) => ({ ...previous, error: toApiError(cause), loading: false }));
        }
      },
    );
    return () => controller.abort();
  }, [key, attempt]);

  const reload = useCallback(() => {
    setState((previous) => ({ ...previous, error: null, loading: true }));
    setAttempt((previous) => previous + 1);
  }, []);

  const current = state.key === key ? state : initialState<T>(key);
  const { data, error, loading, requestedAt } = current;
  return { data, error, loading, requestedAt, reload };
}
