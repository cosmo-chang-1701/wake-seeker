export interface TileSource {
  url: string;
  /** Leaflet 會當成 HTML 插入，只能來自建置設定，不可放使用者資料 */
  attribution: string;
}

export const DEFAULT_TILE_SOURCE: TileSource = {
  url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
  // OpenStreetMap 授權要求標示來源
  attribution:
    '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
};

/** 須與 scripts/render-nginx-conf.mjs 接受的變數一致 */
const URL_TOKENS = new Set(["{z}", "{x}", "{y}", "{s}", "{r}"]);

/**
 * 網址與來源標示必須成對使用，網址也只能含支援的變數。不符時退回預設，而不是顯示沒有標示來源的地圖，
 * 或讓 Leaflet 因代不出變數而拋出例外、整頁無法使用。
 * 映像建置時的 scripts/render-nginx-conf.mjs 會直接擋下這些設定，但 npm run dev 不會經過它。
 */
export function resolveTileSource(
  url: string | undefined,
  attribution: string | undefined,
): TileSource {
  // 空白的判定須與建置腳本一致，否則前端使用的來源會與 CSP 放行的不同
  const customUrl = url?.trim() ?? "";
  const customAttribution = attribution?.trim() ?? "";
  const supported = (customUrl.match(/\{[^{}]*\}/g) ?? []).every((token) => URL_TOKENS.has(token));
  if (customUrl === "" || customAttribution === "" || !supported) {
    return DEFAULT_TILE_SOURCE;
  }
  return { url: customUrl, attribution: customAttribution };
}
