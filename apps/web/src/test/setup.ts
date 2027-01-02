import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// jsdom 未實作 createSVGRect，Leaflet 靠它判斷能否用 SVG 畫向量圖層
Object.defineProperty(SVGElement.prototype, "createSVGRect", {
  configurable: true,
  writable: true,
  value: () => ({ x: 0, y: 0, width: 0, height: 0 }),
});

// jsdom 31 新增 WebKitCSSMatrix（DOMMatrix 別名）與 webkitTransition，但無真實排版與 transitionend；
// 透過 Leaflet 官方旗標停用 3D 動畫路徑，維持同步縮放與 top/left 定位，也避免受內部 _renderingScheduler 影響
Object.defineProperty(window, "L_DISABLE_3D", {
  configurable: true,
  value: true,
});

// 未啟用 Vitest globals，Testing Library 不會自動清理
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  // 頁面切換存在網址 hash，需歸零以免影響下一個測試
  window.location.hash = "";
});
