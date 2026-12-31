import { describe, expect, it } from "vitest";

import { DEFAULT_TILE_SOURCE, resolveTileSource } from "./tileSource";

const CUSTOM_URL = "https://tiles.example.org/{z}/{x}/{y}.png";
const ATTRIBUTION = "&copy; Example Tiles";

describe("底圖來源", () => {
  it("預設使用 OpenStreetMap 並標示來源", () => {
    expect(resolveTileSource(undefined, undefined)).toEqual(DEFAULT_TILE_SOURCE);
    expect(resolveTileSource("", "")).toEqual(DEFAULT_TILE_SOURCE);
    expect(DEFAULT_TILE_SOURCE.url).toBe("https://tile.openstreetmap.org/{z}/{x}/{y}.png");
    expect(DEFAULT_TILE_SOURCE.attribution).toContain("OpenStreetMap");
  });

  it("網址與來源標示都設定時採用自訂值", () => {
    expect(resolveTileSource(CUSTOM_URL, ATTRIBUTION)).toEqual({
      url: CUSTOM_URL,
      attribution: ATTRIBUTION,
    });
    const all = "https://{s}.tiles.example.org/{z}/{x}/{y}{r}.png";
    expect(resolveTileSource(all, ATTRIBUTION).url).toBe(all);
  });

  it("沒有網址時忽略來源標示", () => {
    expect(resolveTileSource("", ATTRIBUTION)).toEqual(DEFAULT_TILE_SOURCE);
    expect(resolveTileSource(undefined, ATTRIBUTION)).toEqual(DEFAULT_TILE_SOURCE);
  });

  it("只有網址時退回預設，不顯示沒有標示來源的地圖", () => {
    expect(resolveTileSource(CUSTOM_URL, undefined)).toEqual(DEFAULT_TILE_SOURCE);
    expect(resolveTileSource(CUSTOM_URL, "")).toEqual(DEFAULT_TILE_SOURCE);
    expect(resolveTileSource(CUSTOM_URL, "  ")).toEqual(DEFAULT_TILE_SOURCE);
  });

  it.each(["{apikey}", "{-y}", "{ z }"])("網址含不支援的變數 %s 時退回預設", (token) => {
    expect(resolveTileSource(`${CUSTOM_URL}?v=${token}`, ATTRIBUTION)).toEqual(DEFAULT_TILE_SOURCE);
  });
});
