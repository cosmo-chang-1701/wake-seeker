import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

import type { OperatorRole } from "./api/types";

interface RoleContextValue {
  role: OperatorRole;
  setRole: (role: OperatorRole) => void;
}

const RoleContext = createContext<RoleContextValue | null>(null);

/** demo 用角色切換，沒有帳號與權限控管（v1 排除清單） */
export function RoleProvider({ children }: { children: ReactNode }) {
  const [role, setRole] = useState<OperatorRole>("duty_operator");
  const value = useMemo(() => ({ role, setRole }), [role]);
  return <RoleContext.Provider value={value}>{children}</RoleContext.Provider>;
}

export function useRole(): RoleContextValue {
  const value = useContext(RoleContext);
  if (value === null) {
    throw new Error("useRole 必須在 RoleProvider 內使用");
  }
  return value;
}
