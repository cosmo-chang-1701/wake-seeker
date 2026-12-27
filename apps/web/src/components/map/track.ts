import type { TrackPoint } from "../../api/types";

/** 只依後端的 segment_break 斷線；缺口與跳變的判定不在前端重做 */
export function trackSegments(points: TrackPoint[]): [number, number][][] {
  const segments: [number, number][][] = [];
  for (const point of points) {
    const position: [number, number] = [point.lat, point.lon];
    const current = segments[segments.length - 1];
    if (current === undefined || point.segment_break) {
      segments.push([position]);
    } else {
      current.push(position);
    }
  }
  return segments;
}
