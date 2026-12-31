import { TILE_ERROR_LIMIT } from "./config";

export type TileStatus = "waiting" | "online" | "fallback";
export type TileSignal = "load" | "error" | "timeout";

export interface TileState {
  status: TileStatus;
  /** 本次載入嘗試累計的圖磚錯誤數 */
  errors: number;
}

export const INITIAL_TILE_STATE: TileState = { status: "waiting", errors: 0 };

/**
 * 只有「尚未成功載入任何圖磚」時的多次錯誤或逾時才視為離線；
 * 成功過之後的零星錯誤不該讓底圖整個消失。
 */
export function nextTileState(state: TileState, signal: TileSignal): TileState {
  if (state.status !== "waiting") {
    return state;
  }
  if (signal !== "error") {
    return { ...state, status: signal === "load" ? "online" : "fallback" };
  }
  const errors = state.errors + 1;
  return { status: errors < TILE_ERROR_LIMIT ? "waiting" : "fallback", errors };
}
