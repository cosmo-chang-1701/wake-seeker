/**
 * 不確定橢圓幾何輔助函式（純函式，無外部依賴，可供 SVG 預覽與未來 Leaflet 地圖層共用）。
 * 方位角採海事慣例：正北為 0°，順時針遞增。
 */

const EARTH_RADIUS_M = 6_371_008.8;
const DEG_TO_RAD = Math.PI / 180;
const RAD_TO_DEG = 180 / Math.PI;
const MIN_SEGMENTS = 3;
const DEFAULT_SEGMENTS = 36;
const MIN_COS_LAT = 1e-6;

function normalizeSegments(segments: number): number {
  if (!Number.isFinite(segments)) {
    return DEFAULT_SEGMENTS;
  }
  return Math.max(MIN_SEGMENTS, Math.floor(segments));
}

function sanitizeRadius(value: number): number {
  return Number.isFinite(value) && value > 0 ? value : 0;
}

/** 將橢圓參數轉為局部東北座標偏移量（公尺）：東向 e、北向 n。 */
function sampleEllipseOffset(
  semiMajor: number,
  semiMinor: number,
  bearingRad: number,
  angleRad: number,
): { east: number; north: number } {
  // 局部主軸沿 bearingRad（自正北順時針），次軸垂直主軸順時針 90°
  const alongMajor = semiMajor * Math.cos(angleRad);
  const alongMinor = semiMinor * Math.sin(angleRad);
  const sinBearing = Math.sin(bearingRad);
  const cosBearing = Math.cos(bearingRad);
  return {
    east: alongMajor * sinBearing + alongMinor * cosBearing,
    north: alongMajor * cosBearing - alongMinor * sinBearing,
  };
}

/**
 * 產生 SVG `<polygon points="...">` 字串（以半長軸等比縮放至 `maxRadiusPx`）。
 * SVG 的 y 軸朝下，因此北向偏移需取負號。
 */
export function ellipseSvgPoints(
  semiMajorM: number,
  semiMinorM: number,
  bearingDeg: number,
  centerX: number,
  centerY: number,
  maxRadiusPx: number,
  segments = DEFAULT_SEGMENTS,
): string {
  const count = normalizeSegments(segments);
  const majorM = sanitizeRadius(semiMajorM);
  const minorM = sanitizeRadius(semiMinorM);
  const maxAxisM = Math.max(majorM, minorM);
  const targetRadius = sanitizeRadius(maxRadiusPx);
  const bearingRad = (Number.isFinite(bearingDeg) ? bearingDeg : 0) * DEG_TO_RAD;

  // 無有效尺寸時仍輸出等數目中心點，避免 SVG 解析器產生空屬性警告
  const majorPx = maxAxisM > 0 ? targetRadius * (majorM / maxAxisM) : 0;
  const minorPx = maxAxisM > 0 ? targetRadius * (minorM / maxAxisM) : 0;

  const points: string[] = [];
  for (let i = 0; i < count; i += 1) {
    const angleRad = (i / count) * Math.PI * 2;
    const { east, north } = sampleEllipseOffset(majorPx, minorPx, bearingRad, angleRad);
    const x = centerX + east;
    const y = centerY - north;
    points.push(`${x.toFixed(2)},${y.toFixed(2)}`);
  }
  return points.join(" ");
}

/**
 * 產生 WGS84 `[lat, lon]` 多邊形頂點序列，供 Leaflet `L.polygon` 等地圖層直接繪製。
 * 採用球面局部切平面近似，在公尺至數十公里等級的航跡不確定橢圓內誤差極小。
 */
export function ellipseGeoPoints(
  lat: number,
  lon: number,
  semiMajorM: number,
  semiMinorM: number,
  bearingDeg: number,
  segments = DEFAULT_SEGMENTS,
): Array<[number, number]> {
  const count = normalizeSegments(segments);
  const majorM = sanitizeRadius(semiMajorM);
  const minorM = sanitizeRadius(semiMinorM);
  const bearingRad = (Number.isFinite(bearingDeg) ? bearingDeg : 0) * DEG_TO_RAD;
  // 限制極區 cos(lat) 下界，避免除以零產生 Infinity
  const cosLat = Math.max(Math.abs(Math.cos(lat * DEG_TO_RAD)), MIN_COS_LAT);

  const ring: Array<[number, number]> = [];
  for (let i = 0; i < count; i += 1) {
    const angleRad = (i / count) * Math.PI * 2;
    const { east, north } = sampleEllipseOffset(majorM, minorM, bearingRad, angleRad);
    const pointLat = lat + (north / EARTH_RADIUS_M) * RAD_TO_DEG;
    const pointLon = lon + (east / (EARTH_RADIUS_M * cosLat)) * RAD_TO_DEG;
    ring.push([pointLat, pointLon]);
  }
  return ring;
}
