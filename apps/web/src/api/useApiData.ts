import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "./client";

export interface ApiData<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  reload: () => void;
}

interface State<T> {
  key: string;
  data: T | null;
  error: ApiError | null;
  loading: boolean;
}

function initialState<T>(key: string): State<T> {
  return { key, data: null, error: null, loading: true };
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
    loadRef.current(controller.signal).then(
      (data) => {
        // 已取消代表有更新的請求或元件已卸載，舊回應不得覆蓋
        if (!controller.signal.aborted) {
          setState({ key, data, error: null, loading: false });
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
  return { data: current.data, error: current.error, loading: current.loading, reload };
}
