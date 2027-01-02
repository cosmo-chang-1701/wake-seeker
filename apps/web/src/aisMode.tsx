import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { ApiError, fetchAisSourcesStatus, setAisMode } from "./api/client";
import type { AisMode } from "./api/types";
import { useRbacRole } from "./rbacRole";

interface AisModeContextValue {
  mode: AisMode;
  isSynthetic: boolean;
  switching: boolean;
  switchError: string | null;
  revision: number;
  switchMode: (nextMode: AisMode, reason?: string) => Promise<boolean>;
  syncFromStatus: (nextMode: AisMode) => void;
  clearError: () => void;
}

const AisModeContext = createContext<AisModeContextValue | null>(null);

const DEFAULT_REASON: Record<AisMode, string> = {
  synthetic: "前端切換至合成資料模式",
  live: "前端切換至真實 AIS 模式",
};

export function AisModeProvider({ children }: { children: ReactNode }) {
  const { actorRole } = useRbacRole();
  const [mode, setMode] = useState<AisMode>("synthetic");
  const [switching, setSwitching] = useState(false);
  const [switchError, setSwitchError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const switchingRef = useRef(false);
  const activeModeMutationRef = useRef(0);

  useEffect(() => {
    const controller = new AbortController();
    const mutationEpoch = activeModeMutationRef.current;
    fetchAisSourcesStatus(controller.signal)
      .then((status) => {
        if (!controller.signal.aborted && activeModeMutationRef.current === mutationEpoch) {
          setMode(status.mode);
        }
      })
      .catch(() => {
        // 啟動查詢失敗時維持安全預設 synthetic，避免將未知狀態誤標為真實資料
      });
    return () => controller.abort();
  }, []);

  const syncFromStatus = useCallback((nextMode: AisMode) => {
    setMode(nextMode);
  }, []);

  const clearError = useCallback(() => {
    setSwitchError(null);
  }, []);

  const switchMode = useCallback(
    async (nextMode: AisMode, reason?: string): Promise<boolean> => {
      if (switchingRef.current) {
        return false;
      }
      switchingRef.current = true;
      setSwitching(true);
      setSwitchError(null);
      try {
        const result = await setAisMode(
          {
            mode: nextMode,
            actor: "web-user",
            reason: reason ?? DEFAULT_REASON[nextMode],
          },
          actorRole,
        );
        activeModeMutationRef.current += 1;
        setMode(result.mode);
        setRevision((prev) => prev + 1);
        return true;
      } catch (error) {
        const message =
          error instanceof ApiError
            ? error.message
            : "無法切換資料模式，請確認後端服務狀態。";
        setSwitchError(message);
        setRevision((prev) => prev + 1);
        return false;
      } finally {
        switchingRef.current = false;
        setSwitching(false);
      }
    },
    [actorRole],
  );

  const value = useMemo(
    () => ({
      mode,
      isSynthetic: mode === "synthetic",
      switching,
      switchError,
      revision,
      switchMode,
      syncFromStatus,
      clearError,
    }),
    [mode, switching, switchError, revision, switchMode, syncFromStatus, clearError],
  );

  return <AisModeContext.Provider value={value}>{children}</AisModeContext.Provider>;
}

export function useAisMode(): AisModeContextValue {
  const value = useContext(AisModeContext);
  if (value === null) {
    throw new Error("useAisMode 必須在 AisModeProvider 內使用");
  }
  return value;
}

export function useOptionalAisMode(): AisModeContextValue | null {
  return useContext(AisModeContext);
}
