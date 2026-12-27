/** 合成資料海域的起始視角；資料載入後會改依資料範圍調整 */
export const INITIAL_VIEW = { center: [24.7, 122.3] as [number, number], zoom: 9 };

/** 依資料調整視角時的最大縮放，避免只有單一點時放到看不出周邊 */
export const FIT_MAX_ZOOM = 12;

export const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
/** OpenStreetMap 授權要求標示來源 */
export const TILE_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';
/** OpenStreetMap 圖磚提供的最大層級；格線底圖沿用同一上限 */
export const MAP_MAX_ZOOM = 19;

/** 經驗值：離線時部分瀏覽器不會很快回報錯誤，等太久操作員只看得到空白底圖 */
export const TILE_TIMEOUT_MS = 8000;

/** 偵測點只載入最新的一批，數量再多地圖會難以判讀且拖慢繪製 */
export const DETECTION_LIMIT = 500;

/** 與後端事件清單的單次上限一致 */
export const EVENT_LIMIT = 1000;
