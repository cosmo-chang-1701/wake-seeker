import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

import type { RbacRole } from "./api/types";

interface RbacRoleContextValue {
  actorRole: RbacRole;
  setActorRole: (role: RbacRole) => void;
}

const RbacRoleContext = createContext<RbacRoleContextValue | null>(null);

/** 全域共用之 X-Actor-Role 示範權限角色（供 AIS 模式切換與 M7 工作流同步）。 */
export function RbacRoleProvider({
  children,
  initialRole = "operator",
}: {
  children: ReactNode;
  initialRole?: RbacRole;
}) {
  const [actorRole, setActorRole] = useState<RbacRole>(initialRole);
  const value = useMemo(() => ({ actorRole, setActorRole }), [actorRole]);
  return <RbacRoleContext.Provider value={value}>{children}</RbacRoleContext.Provider>;
}

export function useRbacRole(): RbacRoleContextValue {
  const value = useContext(RbacRoleContext);
  if (value === null) {
    throw new Error("useRbacRole 必須在 RbacRoleProvider 內使用");
  }
  return value;
}

/** 允許個別頁面在獨立測試掛載時優雅退回本地 state。 */
export function useOptionalRbacRole(): RbacRoleContextValue | null {
  return useContext(RbacRoleContext);
}
