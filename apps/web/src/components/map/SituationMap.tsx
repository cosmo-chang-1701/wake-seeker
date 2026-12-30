import L from "leaflet";
import "leaflet/dist/leaflet.css";
import {
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type DependencyList,
  type Ref,
} from "react";

import type { Detection, EventSummary, TrackPoint, Vessel } from "../../api/types";
import { formatTime } from "../../labels";
import {
  FIT_MAX_ZOOM,
  INITIAL_VIEW,
  MAP_MAX_ZOOM,
  TILE_ATTRIBUTION,
  TILE_TIMEOUT_MS,
  TILE_URL,
} from "./config";
import { correlationResult, detectionState, DETECTION_STATES } from "./detectionStates";
import { describeEvents, hasPosition } from "./eventLayers";
import { addCoordinateGrid } from "./gridLayer";
import { onActivate, shapeIcon, textElement } from "./leafletElements";
import { nextTileStatus, type TileSignal, type TileStatus } from "./tileStatus";
import { trackSegments } from "./track";

export interface LayerVisibility {
  vessels: boolean;
  track: boolean;
  detections: boolean;
  events: boolean;
}

export interface SituationMapHandle {
  /** 將鍵盤焦點移回事件標記；標記不在畫面上時改移到地圖 */
  focusEvent: (eventId: string) => void;
  /** 將鍵盤焦點移到船舶標記；標記不在畫面上時改移到地圖 */
  focusVessel: (mmsi: string) => void;
}

interface SituationMapProps {
  ref?: Ref<SituationMapHandle>;
  vessels: Vessel[];
  track: TrackPoint[];
  detections: Detection[];
  events: EventSummary[];
  visibility: LayerVisibility;
  /** 首次載入尚未完成時為 false，避免只依部分資料決定視角 */
  readyToFit: boolean;
  selectedMmsi: string | null;
  selectedEventId: string | null;
  onSelectVessel: (mmsi: string) => void;
  onSelectEvent: (eventId: string) => void;
}

interface MapContext {
  map: L.Map;
  fitted: boolean;
}

/** 底圖與離線降級；回傳清除函式 */
function addBaseMap(map: L.Map, onFallback: () => void): () => void {
  let status: TileStatus = "waiting";
  let removeGrid: (() => void) | null = null;
  const tiles = L.tileLayer(TILE_URL, {
    attribution: TILE_ATTRIBUTION,
    maxZoom: MAP_MAX_ZOOM,
  });

  const receive = (signal: TileSignal) => {
    const next = nextTileStatus(status, signal);
    if (next === status) {
      return;
    }
    status = next;
    clearTimeout(timer);
    if (next === "fallback") {
      // 不可用無參數的 off()：會連 Leaflet 移除圖層時解除地圖監聽的掛鉤一起拿掉，之後縮放就出錯
      tiles.off("tileload tileerror");
      tiles.remove();
      removeGrid = addCoordinateGrid(map);
      onFallback();
    }
  };
  const timer = setTimeout(() => receive("timeout"), TILE_TIMEOUT_MS);
  tiles.on("tileload", () => receive("load"));
  tiles.on("tileerror", () => receive("error"));
  tiles.addTo(map);

  return () => {
    clearTimeout(timer);
    tiles.off("tileload tileerror");
    removeGrid?.();
  };
}

/**
 * map.remove() 不會取消 Leaflet 1.9.4 已排程的計時器，之後執行會讀取已移除的圖層而拋出 TypeError。
 * 只能透過私有欄位處理；升級 Leaflet 時需重新確認欄位名稱。
 */
function cancelPendingZoom(map: L.Map): void {
  // 縮放動畫結束的回呼（250 ms）在此旗標為 false 時直接返回
  (map as unknown as { _animatingZoom: boolean })._animatingZoom = false;
  // 滾輪縮放的防抖計時器
  clearTimeout((map.scrollWheelZoom as unknown as { _timer?: number })._timer);
}

/** 可開關的圖層群組，開關只負責掛上或移除 */
function useLayerGroup(context: MapContext | null, visible: boolean): L.LayerGroup {
  const [group] = useState(() => L.layerGroup());

  useEffect(() => {
    if (context === null || !visible) {
      return;
    }
    group.addTo(context.map);
    return () => {
      group.remove();
    };
  }, [context, group, visible]);
  return group;
}

/** 資料改變時整層重建的圖層 */
function useLayer(
  context: MapContext | null,
  visible: boolean,
  build: (group: L.LayerGroup) => void,
  dependencies: DependencyList,
): void {
  const group = useLayerGroup(context, visible);

  useEffect(() => {
    group.clearLayers();
    build(group);
  }, dependencies);
}

function markSelected(marker: L.Marker, selected: boolean): void {
  const element = marker.getElement();
  element?.classList.toggle("is-selected", selected);
  if (selected) {
    element?.setAttribute("aria-current", "true");
  } else {
    element?.removeAttribute("aria-current");
  }
}

export function SituationMap({
  ref,
  vessels,
  track,
  detections,
  events,
  visibility,
  readyToFit,
  selectedMmsi,
  selectedEventId,
  onSelectVessel,
  onSelectEvent,
}: SituationMapProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [context, setContext] = useState<MapContext | null>(null);
  const [offline, setOffline] = useState(false);
  const vesselMarkers = useRef(new Map<string, L.Marker>());
  const eventMarkers = useRef(new Map<string, L.Marker>());
  // 標記的事件處理器讀取最新的回呼，父層重新 render 時不必重建圖層
  const callbacks = useRef({ onSelectVessel, onSelectEvent });

  useEffect(() => {
    callbacks.current = { onSelectVessel, onSelectEvent };
  });

  useImperativeHandle(ref, () => ({
    focusEvent(eventId) {
      const marker = eventMarkers.current.get(eventId)?.getElement();
      (marker ?? containerRef.current)?.focus();
    },
    focusVessel(mmsi) {
      const marker = vesselMarkers.current.get(mmsi)?.getElement();
      (marker ?? containerRef.current)?.focus();
    },
  }));

  useEffect(() => {
    const container = containerRef.current;
    if (container === null) {
      return;
    }
    // 上限設在地圖本身：改用格線後沒有圖磚圖層可限制縮放
    const map = L.map(container, { maxZoom: MAP_MAX_ZOOM, zoomControl: false }).setView(
      INITIAL_VIEW.center,
      INITIAL_VIEW.zoom,
    );
    // 預設縮放按鈕的名稱是英文，須自行建立才能指定中文
    L.control.zoom({ zoomInTitle: "放大", zoomOutTitle: "縮小" }).addTo(map);
    // 掛在地圖而非圖磚圖層上，改用離線格線後仍保留
    map.attributionControl.addAttribution("船舶、偵測與事件為合成資料");
    setOffline(false);
    const removeBaseMap = addBaseMap(map, () => setOffline(true));
    // Leaflet 只追蹤視窗縮放；開啟事件明細造成的容器寬度變化需另外通知
    const observer =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver(() => map.invalidateSize());
    observer?.observe(container);
    setContext({ map, fitted: false });
    return () => {
      observer?.disconnect();
      removeBaseMap();
      cancelPendingZoom(map);
      map.remove();
    };
  }, []);

  useLayer(
    context,
    visibility.track,
    (group) => {
      for (const segment of trackSegments(track)) {
        if (segment.length === 1) {
          // 單一點畫不成線，以圓點呈現才看得到
          L.circleMarker(segment[0], {
            radius: 3,
            color: "#5b2a86",
            fillOpacity: 1,
            interactive: false,
            className: "map-track-point",
          }).addTo(group);
        } else {
          L.polyline(segment, {
            color: "#5b2a86",
            weight: 3,
            interactive: false,
            className: "map-track-line",
          }).addTo(group);
        }
      }
    },
    [track],
  );

  useLayer(
    context,
    visibility.detections,
    (group) => {
      for (const detection of detections) {
        const state = detectionState(detection.correlation_status);
        const style = DETECTION_STATES[state];
        const summary = [
          `RF 偵測 ${detection.detection_id}`,
          `感測站 ${detection.station_id}`,
          formatTime(detection.event_time),
          correlationResult(detection),
          ...(detection.fingerprint_id === null ? [] : [`指紋 ${detection.fingerprint_id}`]),
        ].join("，");
        L.circleMarker([detection.lat, detection.lon], {
          radius: 4,
          weight: 2,
          color: style.color,
          fillOpacity: style.fillOpacity,
          dashArray: style.dashArray,
          className: `map-detection map-detection-${state}`,
        })
          .bindTooltip(textElement(summary))
          .addTo(group);
      }
    },
    [detections],
  );

  useLayer(
    context,
    visibility.vessels,
    (group) => {
      vesselMarkers.current.clear();
      for (const vessel of vessels) {
        const marker = L.marker([vessel.lat, vessel.lon], {
          icon: shapeIcon("map-shape map-shape-vessel", vessel.cog),
          title: `船舶 ${vessel.mmsi}，${vessel.ship_type}，${formatTime(vessel.last_event_time)}`,
        });
        onActivate(marker, () => callbacks.current.onSelectVessel(vessel.mmsi));
        marker.addTo(group);
        vesselMarkers.current.set(vessel.mmsi, marker);
      }
    },
    [vessels],
  );

  useLayer(
    context,
    visibility.events,
    (group) => {
      for (const item of describeEvents(events)) {
        if (item.uncertaintyRadiusM !== null) {
          L.circle(item.position, {
            radius: item.uncertaintyRadiusM,
            color: "#b3261e",
            weight: 1,
            fillOpacity: 0.08,
            interactive: false,
            className: "map-uncertainty",
          }).addTo(group);
        }
      }
    },
    [events],
  );

  // 事件標記依 event_id 沿用而不重建：移除元素會遺失鍵盤焦點，重新聚焦又會讓 Leaflet 平移視角
  const eventGroup = useLayerGroup(context, visibility.events);
  useEffect(() => {
    const items = describeEvents(events);
    const listed = new Set(items.map((item) => item.eventId));
    for (const [eventId, marker] of eventMarkers.current) {
      if (!listed.has(eventId)) {
        const element = marker.getElement();
        // 圖層隱藏時 getElement() 回傳 null（型別宣告只寫 undefined），需以真值判斷
        if (element && element === document.activeElement) {
          containerRef.current?.focus();
        }
        eventGroup.removeLayer(marker);
        eventMarkers.current.delete(eventId);
      }
    }
    for (const item of items) {
      const icon = shapeIcon(`map-shape map-shape-${item.shape}`, 0, item.offset);
      const existing = eventMarkers.current.get(item.eventId);
      if (existing === undefined) {
        const marker = L.marker(item.position, {
          icon,
          title: item.title,
          // 事件是處置對象，重疊時需壓在船舶之上
          zIndexOffset: 1000,
        });
        onActivate(marker, () => callbacks.current.onSelectEvent(item.eventId));
        marker.addTo(eventGroup);
        eventMarkers.current.set(item.eventId, marker);
      } else {
        existing.setLatLng(item.position);
        // setIcon 沿用同一個 div，但不會更新其 title
        existing.setIcon(icon);
        existing.options.title = item.title;
        const element = existing.getElement();
        if (element) {
          element.title = item.title;
        }
      }
    }
  }, [events]);

  // 選取狀態直接改 class，重建標記會讓鍵盤焦點遺失
  useEffect(() => {
    for (const [mmsi, marker] of vesselMarkers.current) {
      markSelected(marker, mmsi === selectedMmsi);
    }
    for (const [eventId, marker] of eventMarkers.current) {
      markSelected(marker, eventId === selectedEventId);
    }
  }, [context, vessels, events, visibility, selectedMmsi, selectedEventId]);

  useEffect(() => {
    // 只在首次載入後調整一次，之後重新整理不可搶走操作員的視角
    if (context === null || context.fitted || !readyToFit) {
      return;
    }
    const positions = [...vessels, ...detections, ...events.filter(hasPosition)].map(
      (item): [number, number] => [item.lat, item.lon],
    );
    // 沒有任何位置時不算調整過，之後重試成功仍可依資料調整
    if (positions.length > 0) {
      context.fitted = true;
      context.map.fitBounds(L.latLngBounds(positions), {
        maxZoom: FIT_MAX_ZOOM,
        animate: false,
      });
    }
  }, [context, readyToFit, vessels, detections, events]);

  return (
    <div className="overflow-hidden rounded-[var(--radius-frame)] border border-rule-strong bg-[#e4edf2]">
      <p
        role="status"
        className="m-0 font-bold [&:not(:empty)]:border-b [&:not(:empty)]:border-warning-border [&:not(:empty)]:bg-warning-bg [&:not(:empty)]:px-3 [&:not(:empty)]:py-1.5 [&:not(:empty)]:text-[0.8125rem] [&:not(:empty)]:text-warning-ink"
      >
        {offline && "無法載入圖磚，已改用座標格線"}
      </p>
      <div
        ref={containerRef}
        className="situation-map h-[62vh] min-h-[24rem] lg:h-[calc(100vh-14.5rem)] lg:min-h-[30rem]"
        role="region"
        aria-label="海域態勢圖"
      />
    </div>
  );
}
