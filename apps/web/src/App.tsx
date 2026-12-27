import { useSyncExternalStore } from "react";

import type { OperatorRole } from "./api/types";
import { ROLE_LABELS } from "./labels";
import { EventsPage } from "./pages/EventsPage";
import { MapPage } from "./pages/MapPage";
import { RoleProvider, useRole } from "./role";

function subscribeHash(onChange: () => void): () => void {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

function isOperatorRole(value: string): value is OperatorRole {
  return Object.hasOwn(ROLE_LABELS, value);
}

function RoleSelect() {
  const { role, setRole } = useRole();
  return (
    <label className="role-select">
      操作角色（demo）
      <select
        value={role}
        onChange={(event) => {
          if (isOperatorRole(event.target.value)) {
            setRole(event.target.value);
          }
        }}
      >
        {Object.entries(ROLE_LABELS).map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
    </label>
  );
}

function Workbench() {
  // 只有兩個頁面，用網址 hash 即可支援重新整理與上一頁，不需引入路由套件
  const hash = useSyncExternalStore(subscribeHash, () => window.location.hash);
  const page = hash.startsWith("#/events") ? "events" : "map";

  return (
    <>
      <header className="app-header">
        <h1>Harbor Signal Platform</h1>
        {/* 規格要求清楚標示資料來源，避免被誤認為真實海事資訊 */}
        <strong className="synthetic-badge">合成資料</strong>
        <nav aria-label="主要頁面">
          <a href="#/map" aria-current={page === "map" ? "page" : undefined}>
            態勢地圖
          </a>
          <a href="#/events" aria-current={page === "events" ? "page" : undefined}>
            事件清單
          </a>
        </nav>
        <RoleSelect />
      </header>
      <main>{page === "events" ? <EventsPage /> : <MapPage />}</main>
    </>
  );
}

export function App() {
  return (
    <RoleProvider>
      <Workbench />
    </RoleProvider>
  );
}
