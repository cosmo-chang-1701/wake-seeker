import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import type { OperatorRole } from "./api/types";
import { ErrorBoundary } from "./components/ErrorBoundary";
import {
  DispositionNotices,
  DispositionProvider,
  useOpenEventRequest,
} from "./dispositions";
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

const TITLE_SUFFIX = "Harbor Signal Platform（合成資料）";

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
      <span className="role-select-label">操作角色（示範）</span>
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

function BrandMark() {
  return (
    <svg
      className="brand-mark"
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="1.75" opacity="0.45" />
      <circle cx="12" cy="12" r="4.5" stroke="currentColor" strokeWidth="1.75" opacity="0.85" />
      <line x1="12" y1="12" x2="18.5" y2="5.5" stroke="#5FB3E4" strokeWidth="2" strokeLinecap="round" />
      <circle cx="12" cy="12" r="1.75" fill="#F5D78E" />
    </svg>
  );
}

function Workbench() {
  // 頁面少且層級淺，用網址 hash 即可支援重新整理與上一頁，不需引入路由套件
  const hash = useSyncExternalStore(subscribeHash, () => window.location.hash);
  const route = parseHash(hash);
  const mainRef = useRef<HTMLElement>(null);
  // 網址已是該事件時點通知不會改變路由，出錯的頁面須靠開啟要求離開錯誤狀態
  const [openRequests, setOpenRequests] = useState(0);
  const countOpenRequest = useCallback(() => setOpenRequests((previous) => previous + 1), []);
  useOpenEventRequest(countOpenRequest);

  const pageLabel = NAV_ITEMS.find((item) => item.page === route.page)?.label ?? "";
  useEffect(() => {
    document.title = `${pageLabel}｜${TITLE_SUFFIX}`;
  }, [pageLabel]);

  return (
    <>
      <header className="app-header">
        <div className="app-header-inner">
          <div className="app-brand">
            <BrandMark />
            <h1>Harbor Signal Platform</h1>
            {/* 規格要求清楚標示資料來源，避免被誤認為真實海事資訊 */}
            <strong className="synthetic-badge">合成資料</strong>
          </div>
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
        </div>
      </header>
      <main ref={mainRef} className="app-main" tabIndex={-1}>
        {/* 邊界只包住頁面，出錯時導覽、合成資料標示與處置通知仍可使用 */}
        <ErrorBoundary
          resetKey={`${route.page}/${route.eventId ?? ""}/${openRequests}`}
          fallbackRef={mainRef}
        >
          <CurrentPage {...route} />
        </ErrorBoundary>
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
