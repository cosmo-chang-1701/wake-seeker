import { resolveTileSource } from "./tileSource";

/** 合成資料海域的起始視角；資料載入後會改依資料範圍調整 */
export const INITIAL_VIEW = { center: [24.7, 122.3] as [number, number], zoom: 9 };

/** 依資料調整視角時的最大縮放，避免只有單一點時放到看不出周邊 */
export const FIT_MAX_ZOOM = 12;

/** 建置時可改用其他圖磚服務，未設定時使用 OpenStreetMap */
export const TILE_SOURCE = resolveTileSource(
  import.meta.env.VITE_TILE_URL,
  import.meta.env.VITE_TILE_ATTRIBUTION,
);
/**
 * OpenStreetMap 圖磚提供的最大層級；格線底圖沿用同一上限。
 * 自訂的底圖來源同樣須提供 256 px（Leaflet 預設尺寸）的 XYZ 圖磚到此層級
 */
export const MAP_MAX_ZOOM = 19;

/** 經驗值：離線時部分瀏覽器不會很快回報錯誤，等太久操作員只看得到空白底圖 */
export const TILE_TIMEOUT_MS = 8000;

/** 經驗值：個別圖磚偶發失敗很常見，累積到此數且沒有任何成功才視為離線；圖磚較少的視野由逾時處理 */
export const TILE_ERROR_LIMIT = 3;

/** 偵測點只載入最新的一批，數量再多地圖會難以判讀且拖慢繪製 */
export const DETECTION_LIMIT = 500;

/** 與後端事件清單的單次上限一致 */
export const EVENT_LIMIT = 1000;
