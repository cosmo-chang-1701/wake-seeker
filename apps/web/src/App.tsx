import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { AisModeProvider, useAisMode } from "./aisMode";
import type { EventStatus, OperatorRole } from "./api/types";
import { ErrorBoundary } from "./components/ErrorBoundary";
import {
  DispositionNotices,
  DispositionProvider,
  useOpenEventRequest,
} from "./dispositions";
import { isEventStatus, ROLE_LABELS } from "./labels";
import { EventsPage } from "./pages/EventsPage";
import { MapPage } from "./pages/MapPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PipelinePage } from "./pages/PipelinePage";
import { SystemPage } from "./pages/SystemPage";
import { TracksPage } from "./pages/TracksPage";
import { WorkflowPage } from "./pages/WorkflowPage";
import { RbacRoleProvider } from "./rbacRole";
import { RoleProvider, useRole } from "./role";

type Page = "overview" | "map" | "tracks" | "events" | "pipeline" | "system" | "workflow";

/** 依導覽顯示順序排列 */
const NAV_ITEMS: { page: Page; label: string }[] = [
  { page: "overview", label: "態勢總覽" },
  { page: "map", label: "態勢地圖" },
  { page: "tracks", label: "航跡本體" },
  { page: "events", label: "事件清單" },
  { page: "pipeline", label: "資料管線" },
  { page: "system", label: "系統狀態" },
  { page: "workflow", label: "工作流與方案" },
];

/** 單色線條導覽圖示（CSP 安全，aria-hidden 不影響連結 textContent） */
function NavIcon({ page }: { page: Page }) {
  const props = {
    width: 16,
    height: 16,
    viewBox: "0 0 20 20",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.65,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    className: "shrink-0 opacity-80 group-aria-[current=page]:opacity-100 group-aria-[current=page]:text-[#7cc6f2]",
    "aria-hidden": true,
  };
  switch (page) {
    case "overview":
      return (
        <svg {...props}>
          <rect x="2.5" y="2.5" width="6.5" height="6.5" rx="1" />
          <rect x="11" y="2.5" width="6.5" height="6.5" rx="1" />
          <rect x="2.5" y="11" width="6.5" height="6.5" rx="1" />
          <rect x="11" y="11" width="6.5" height="6.5" rx="1" />
        </svg>
      );
    case "map":
      return (
        <svg {...props}>
          <path d="M2.5 5.5l5-2 5 2 5-2v11l-5 2-5-2-5 2v-11z" />
          <path d="M7.5 3.5v11M12.5 5.5v11" />
        </svg>
      );
    case "tracks":
      return (
        <svg {...props}>
          <circle cx="4.5" cy="14.5" r="2" />
          <circle cx="10" cy="7.5" r="2" />
          <circle cx="15.5" cy="4.5" r="2" />
          <path d="M6 13l2.6-3.9M11.7 6.5l2.1-1.1" />
        </svg>
      );
    case "events":
      return (
        <svg {...props}>
          <path d="M10 3L2.5 16.5h15L10 3z" />
          <path d="M10 8.2v3.8" />
          <circle cx="10" cy="14.2" r="0.6" fill="currentColor" stroke="none" />
        </svg>
      );
    case "pipeline":
      return (
        <svg {...props}>
          <rect x="2" y="7" width="4" height="6" rx="0.8" />
          <rect x="8" y="4" width="4" height="12" rx="0.8" />
          <rect x="14" y="7" width="4" height="6" rx="0.8" />
          <path d="M6 10h2M12 10h2" />
        </svg>
      );
    case "system":
      return (
        <svg {...props}>
          <path d="M2.5 10h3l2-5 3.5 10 2.5-6.5 1.5 1.5h2.5" />
        </svg>
      );
    case "workflow":
      return (
        <svg {...props}>
          <rect x="2.5" y="3" width="4.5" height="14" rx="0.8" />
          <rect x="8.5" y="3" width="4.5" height="9.5" rx="0.8" />
          <rect x="14.5" y="3" width="3" height="6" rx="0.8" />
        </svg>
      );
  }
}

function titleSuffixForMode(isSynthetic: boolean): string {
  return isSynthetic
    ? "Harbor Signal Platform（合成資料）"
    : "Harbor Signal Platform（真實模式・無對帳）";
}

function AisModeControl() {
  const { mode, isSynthetic, switching, switchError, switchMode } = useAisMode();
  const nextMode = mode === "synthetic" ? "live" : "synthetic";

  return (
    <div className="flex flex-wrap items-center gap-2 lg:flex-col lg:items-stretch lg:gap-1.5">
      {/* 規格要求清楚標示資料來源，避免被誤認為真實海事資訊 */}
      <strong
        className={
          isSynthetic
            ? "inline-flex w-fit items-center whitespace-nowrap rounded-[var(--radius-badge)] border border-synthetic-border bg-synthetic-bg px-2 py-0.5 text-xs leading-snug font-bold text-synthetic-ink"
            : "inline-flex w-fit items-center whitespace-nowrap rounded-[var(--radius-badge)] border border-[#5fb3e4] bg-[#0c5e8c] px-2 py-0.5 text-xs leading-snug font-bold text-white"
        }
      >
        {isSynthetic ? "合成資料" : "真實模式"}
      </strong>
      <button
        type="button"
        aria-pressed={!isSynthetic}
        disabled={switching}
        onClick={() => {
          void switchMode(nextMode);
        }}
        className="cursor-pointer whitespace-nowrap rounded-[var(--radius-control)] border border-[#32546e] bg-beacon px-2.5 py-1 text-center text-xs font-semibold text-white transition-colors hover:border-[#62b5e5] hover:bg-[#1f5070] focus-visible:outline-[#7cc6f2] disabled:cursor-not-allowed disabled:opacity-60 lg:w-full"
      >
        {switching ? "切換中…" : isSynthetic ? "切至真實模式" : "切至合成模式"}
      </button>
      {switchError !== null && (
        <p role="alert" className="m-0 max-w-[190px] text-[11px] leading-snug text-[#ffd2cc]">
          {switchError}
        </p>
      )}
    </div>
  );
}

interface Route {
  page: Page;
  eventId?: string;
  status?: EventStatus;
}

function parseHash(hash: string): Route {
  if (hash === "#/events" || hash.startsWith("#/events/") || hash.startsWith("#/events?")) {
    // 只接受完整的事件編號與已知狀態，避免把網址中的任意字串帶進 API，
    // 被截斷的連結也不會讓使用者看到後端的格式錯誤
    const status = /^#\/events\?status=([a-z_]+)$/.exec(hash)?.[1] ?? "";
    return {
      page: "events",
      eventId: /^#\/events\/(evt-[0-9a-f]{16})$/.exec(hash)?.[1],
      status: isEventStatus(status) ? status : undefined,
    };
  }
  const match = NAV_ITEMS.find((item) => hash === `#/${item.page}`);
  return { page: match?.page ?? "overview" };
}

function CurrentPage({ page, eventId, status }: Route) {
  switch (page) {
    case "overview":
      return <OverviewPage />;
    case "map":
      return <MapPage />;
    case "tracks":
      return <TracksPage />;
    case "events":
      return <EventsPage initialEventId={eventId} initialStatus={status} />;
    case "pipeline":
      return <PipelinePage />;
    case "system":
      return <SystemPage />;
    case "workflow":
      return <WorkflowPage />;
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
    <label className="flex items-center gap-2 whitespace-nowrap text-xs text-[#c7d7e3] lg:flex-col lg:items-stretch lg:gap-1.5">
      <span className="font-medium">操作角色（示範）</span>
      <select
        className="cursor-pointer rounded-[var(--radius-control)] border border-[#32546e] bg-beacon px-2.5 py-1.5 text-sm font-medium text-white transition-colors hover:border-[#62b5e5] focus-visible:outline-[#7cc6f2]"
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
      className="block shrink-0 text-[#cfe0eb]"
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="1.75" opacity="0.45" />
      <circle cx="12" cy="12" r="4.5" stroke="currentColor" strokeWidth="1.75" opacity="0.85" />
      <line x1="12" y1="12" x2="18.5" y2="5.5" stroke="#5FB3E4" strokeWidth="2" strokeLinecap="round" />
      <circle cx="12" cy="12" r="1.75" fill="#F4D58D" />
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

  const { isSynthetic } = useAisMode();
  const pageLabel = NAV_ITEMS.find((item) => item.page === route.page)?.label ?? "";
  useEffect(() => {
    document.title = `${pageLabel}｜${titleSuffixForMode(isSynthetic)}`;
  }, [pageLabel, isSynthetic]);

  return (
    <div className="flex min-h-screen flex-col bg-tidewater lg:flex-row">
      {/* 桌面版為左側深海藍指揮軌，行動版收合為精簡頂列 */}
      <header className="sticky top-0 z-20 border-b border-sounding-deep bg-sounding text-ink-inverse lg:sticky lg:top-0 lg:flex lg:h-screen lg:w-56 lg:shrink-0 lg:flex-col lg:border-r lg:border-b-0">
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-2.5 lg:h-full lg:flex-col lg:flex-nowrap lg:items-stretch lg:justify-start lg:gap-0 lg:px-0 lg:py-5">
          <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 lg:flex-col lg:items-stretch lg:gap-3 lg:border-b lg:border-white/10 lg:px-4 lg:pb-5">
            <div className="flex items-center gap-2.5">
              <BrandMark />
              <h1 className="m-0 whitespace-nowrap text-[1.0625rem] leading-tight font-bold tracking-[-0.015em] text-ink-inverse lg:whitespace-normal">
                Harbor Signal Platform
              </h1>
            </div>
            <AisModeControl />
          </div>

          <nav
            aria-label="主要頁面"
            className="nav-scroll-strip order-3 flex w-full items-center gap-1 overflow-x-auto border-t border-white/12 pt-2 lg:order-none lg:mt-4 lg:flex-1 lg:flex-col lg:items-stretch lg:gap-0.5 lg:overflow-visible lg:border-t-0 lg:px-2.5 lg:pt-0"
          >
            {NAV_ITEMS.map((item) => {
              const active = route.page === item.page;
              return (
                <a
                  key={item.page}
                  href={`#/${item.page}`}
                  aria-current={active ? "page" : undefined}
                  className={
                    active
                      ? "group relative inline-flex shrink-0 items-center gap-2.5 whitespace-nowrap rounded-[var(--radius-control)] border-b-2 border-[#5fb3e4] bg-white/12 px-3 py-1.5 text-[0.9375rem] font-bold text-white no-underline transition-colors hover:text-white focus-visible:outline-[#7cc6f2] lg:rounded-l-[var(--radius-badge)] lg:rounded-r-[var(--radius-control)] lg:border-b-0 lg:border-l-[3px] lg:border-[#5fb3e4] lg:px-3 lg:py-2"
                      : "group relative inline-flex shrink-0 items-center gap-2.5 whitespace-nowrap rounded-[var(--radius-control)] border-b-2 border-transparent px-3 py-1.5 text-[0.9375rem] font-medium text-[#c5d7e4] no-underline transition-colors hover:bg-beacon/65 hover:text-white focus-visible:outline-[#7cc6f2] lg:rounded-l-[var(--radius-badge)] lg:rounded-r-[var(--radius-control)] lg:border-b-0 lg:border-l-[3px] lg:border-transparent lg:px-3 lg:py-2"
                  }
                >
                  <NavIcon page={item.page} />
                  {item.label}
                </a>
              );
            })}
          </nav>

          <div className="lg:mt-auto lg:border-t lg:border-white/12 lg:px-4 lg:pt-4">
            <RoleSelect />
          </div>
        </div>
      </header>

      <div className="flex min-w-0 flex-1 flex-col">
        <main
          ref={mainRef}
          className="mx-auto w-full max-w-[1600px] flex-1 px-4 pt-5 pb-10 focus:outline-none sm:px-6 lg:px-8 lg:pt-6"
          tabIndex={-1}
        >
          {/* 邊界只包住頁面，出錯時導覽、合成資料標示與處置通知仍可使用 */}
          <ErrorBoundary
            resetKey={`${route.page}/${route.eventId ?? ""}/${route.status ?? ""}/${openRequests}`}
            fallbackRef={mainRef}
          >
            <CurrentPage {...route} />
          </ErrorBoundary>
        </main>
        <DispositionNotices fallbackRef={mainRef} />
      </div>
    </div>
  );
}

export function App() {
  return (
    <RoleProvider>
      <RbacRoleProvider>
        <AisModeProvider>
          <DispositionProvider>
            <Workbench />
          </DispositionProvider>
        </AisModeProvider>
      </RbacRoleProvider>
    </RoleProvider>
  );
}
