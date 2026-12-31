// 建置時依底圖來源產生 nginx 設定範本，讓 CSP 的 img-src 只放行實際使用的那一個圖磚來源。
// 用法：node render-nginx-conf.mjs <nginx.conf>，結果寫到 stdout。
// 用 .mjs 而非 TypeScript：建置映像與開發機的 Node 版本未必都能直接執行 .ts。
// 錯誤訊息不回顯整個網址，以免其中的 API key 留在建置紀錄
import { readFileSync } from "node:fs";

const PLACEHOLDER = "${TILE_IMG_SOURCE}";
// 須與 src/components/map/tileSource.ts 的預設網址一致
const DEFAULT_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
// 須與 tileSource.ts 一致。Leaflet 遇到代不出的網址變數會拋出例外，使地圖頁面無法使用
const URL_TOKENS = new Set(["{z}", "{x}", "{y}", "{s}", "{r}"]);

function configuredTileUrl() {
  // 空白的判定須與 tileSource.ts 一致，否則 CSP 放行的來源會與前端使用的不同
  const url = (process.env.VITE_TILE_URL ?? "").trim();
  const attribution = (process.env.VITE_TILE_ATTRIBUTION ?? "").trim();
  if ((url === "") !== (attribution === "")) {
    throw new Error("VITE_TILE_URL 與 VITE_TILE_ATTRIBUTION 必須一起設定，或兩者都留空");
  }
  return url === "" ? DEFAULT_TILE_URL : url;
}

/** 由圖磚網址範本推得 CSP 的來源（協定、主機與埠號） */
function tileImageSource(url) {
  const absolute = /^(https?):\/\/([^/?#]+)/i.exec(url);
  if (absolute === null) {
    throw new Error("VITE_TILE_URL 必須是 http:// 或 https:// 開頭的完整網址");
  }
  const [, scheme, authority] = absolute;
  if (authority.includes("@")) {
    throw new Error("VITE_TILE_URL 不可包含使用者帳號或密碼");
  }
  const unsupported = (url.match(/\{[^{}]*\}/g) ?? []).find((token) => !URL_TOKENS.has(token));
  if (unsupported !== undefined) {
    // 大括號內可能是誤填的金鑰，只有看起來像變數名稱（不含數字且不長）時才寫進建置紀錄
    const name = /^\{ *[a-z_-]{1,20} *\}$/i.test(unsupported) ? ` ${unsupported}` : "";
    throw new Error(`VITE_TILE_URL 含有不支援的變數${name}`);
  }
  if (!["{z}", "{x}", "{y}"].every((token) => url.includes(token))) {
    throw new Error("VITE_TILE_URL 必須包含 {z}、{x} 與 {y}");
  }

  // CSP 的萬用字元只能取代整個最左邊的主機名稱段落
  const wildcard = authority.startsWith("{s}.");
  if (url.split("{s}").length - 1 > (wildcard ? 1 : 0)) {
    throw new Error("VITE_TILE_URL 的 {s} 只能單獨作為主機名稱的第一段");
  }
  const hostAndPort = wildcard ? authority.slice("{s}.".length) : authority;
  const parts = /^([^:]*)(?::\d*)?$/.exec(hostAndPort);
  // 嚴格限制字元，避免主機名稱改變 CSP 或 nginx 設定的語意
  if (parts === null || !/^[a-z0-9-]+(\.[a-z0-9-]+)*\.?$/i.test(parts[1])) {
    throw new Error(
      "VITE_TILE_URL 的主機名稱只能包含英數字、. 與 -（不支援 IPv6 位址，非英文網域請用 punycode）",
    );
  }
  // {s} 之後須是圖磚提供者自己控制的網域，CSP 會放行其下所有子網域。這裡只能擋下段數不足，
  // 無法辨識 co.uk 這類公共後綴
  if (wildcard && !/\.[^.]/.test(parts[1])) {
    throw new Error("VITE_TILE_URL 的 {s} 之後至少要有兩段網域，避免放行整個頂層網域");
  }
  // 最後一段是數字（含十六進位）時瀏覽器視為 IPv4 位址，位址沒有子網域可言
  if (wildcard && /\.(\d+|0x[0-9a-f]*)\.?$/i.test(parts[1])) {
    throw new Error("VITE_TILE_URL 的 {s} 不可用於 IP 位址");
  }

  let origin;
  try {
    origin = new URL(`${scheme}://${hostAndPort}`);
  } catch {
    throw new Error("VITE_TILE_URL 的主機名稱或埠號不合法");
  }
  return wildcard ? `${origin.protocol}//*.${origin.host}` : origin.origin;
}

function render(input) {
  if (input === undefined) {
    throw new Error("用法：node render-nginx-conf.mjs <nginx.conf>");
  }
  const source = tileImageSource(configuredTileUrl());
  const parts = readFileSync(input, "utf8").split(PLACEHOLDER);
  if (parts.length !== 2) {
    throw new Error(`${input} 的 ${PLACEHOLDER} 必須恰好出現一次，實際為 ${parts.length - 1} 次`);
  }
  return parts.join(source);
}

try {
  process.stdout.write(render(process.argv[2]));
} catch (error) {
  process.stderr.write(`render-nginx-conf: ${error instanceof Error ? error.message : error}\n`);
  process.exitCode = 1;
}
