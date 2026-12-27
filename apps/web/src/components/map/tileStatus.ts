export type TileStatus = "waiting" | "online" | "fallback";
export type TileSignal = "load" | "error" | "timeout";

/**
 * 只有「尚未成功載入任何圖磚」時的錯誤或逾時才視為離線；
 * 成功過之後的零星錯誤不該讓底圖整個消失。
 */
export function nextTileStatus(status: TileStatus, signal: TileSignal): TileStatus {
  if (status !== "waiting") {
    return status;
  }
  return signal === "load" ? "online" : "fallback";
}
