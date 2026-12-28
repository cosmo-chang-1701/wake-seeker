import { useRef, useSyncExternalStore } from "react";

import type { OperatorRole } from "./api/types";
import { DispositionNotices, DispositionProvider } from "./dispositions";
import { ROLE_LABELS } from "./labels";
import { EventsPage } from "./pages/EventsPage";
import { MapPage } from "./pages/MapPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PipelinePage } from "./pages/PipelinePage";
import { SystemPage } from "./pages/SystemPage";
import { RoleProvider, useRole } from "./role";

type Page = "overview" | "map" | "events" | "pipeline" | "system";

/** 依導覽顯示順序排列 */
const NAV_ITEMS: { page: Page; label: string }[] = [
  { page: "overview", label: "態勢總覽" },
  { page: "map", label: "態勢地圖" },
  { page: "events", label: "事件清單" },
  { page: "pipeline", label: "資料管線" },
  { page: "system", label: "系統狀態" },
];

interface Route {
  page: Page;
  eventId?: string;
}

function parseHash(hash: string): Route {
  if (hash === "#/events" || hash.startsWith("#/events/")) {
    // 只接受事件編號格式，避免把網址中的任意字串帶進 API 路徑
    return { page: "events", eventId: /^#\/events\/(evt-[0-9a-f]+)$/.exec(hash)?.[1] };
  }
  const match = NAV_ITEMS.find((item) => hash === `#/${item.page}`);
  return { page: match?.page ?? "overview" };
}

function CurrentPage({ page, eventId }: Route) {
  switch (page) {
    case "overview":
      return <OverviewPage />;
    case "map":
      return <MapPage />;
    case "events":
      return <EventsPage initialEventId={eventId} />;
    case "pipeline":
      return <PipelinePage />;
    case "system":
      return <SystemPage />;
  }
}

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
  // 頁面少且層級淺，用網址 hash 即可支援重新整理與上一頁，不需引入路由套件
  const hash = useSyncExternalStore(subscribeHash, () => window.location.hash);
  const route = parseHash(hash);
  const mainRef = useRef<HTMLElement>(null);

  return (
    <>
      <header className="app-header">
        <h1>Harbor Signal Platform</h1>
        {/* 規格要求清楚標示資料來源，避免被誤認為真實海事資訊 */}
        <strong className="synthetic-badge">合成資料</strong>
        <nav aria-label="主要頁面">
          {NAV_ITEMS.map((item) => (
            <a
              key={item.page}
              href={`#/${item.page}`}
              aria-current={route.page === item.page ? "page" : undefined}
            >
              {item.label}
            </a>
          ))}
        </nav>
        <RoleSelect />
      </header>
      <main ref={mainRef} tabIndex={-1}>
        <CurrentPage {...route} />
      </main>
      <DispositionNotices fallbackRef={mainRef} />
    </>
  );
}

export function App() {
  return (
    <RoleProvider>
      <DispositionProvider>
        <Workbench />
      </DispositionProvider>
    </RoleProvider>
  );
}
