import type { EventType } from "../../api/types";
import { EVENT_TYPE_LABELS } from "../../labels";
import { DETECTION_STATES } from "./detectionStates";
import { EVENT_SHAPES } from "./eventLayers";

export function MapLegend() {
  return (
    <ul
      className="m-0 flex list-none flex-wrap gap-x-5 gap-y-2 p-0 text-[0.8125rem] text-ink-muted"
      aria-label="圖例"
    >
      <li className="flex items-center gap-1.5 whitespace-nowrap">
        <span className="map-shape map-shape-vessel" aria-hidden="true" />
        船舶（箭頭指向航向）
      </li>
      {Object.entries(DETECTION_STATES).map(([state, style]) => (
        <li key={state} className="flex items-center gap-1.5 whitespace-nowrap">
          <span className={`map-legend-dot map-legend-${state}`} aria-hidden="true" />
          RF 偵測（{style.legend}）
        </li>
      ))}
      {(Object.keys(EVENT_SHAPES) as EventType[]).map((type) => (
        <li key={type} className="flex items-center gap-1.5 whitespace-nowrap">
          <span className={`map-shape map-shape-${EVENT_SHAPES[type]}`} aria-hidden="true" />
          {EVENT_TYPE_LABELS[type]}事件
        </li>
      ))}
      <li className="flex items-center gap-1.5 whitespace-nowrap">
        <span className="map-legend-dot map-legend-uncertainty" aria-hidden="true" />
        無 AIS 目標的位置不確定範圍
      </li>
    </ul>
  );
}
