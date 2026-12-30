import { useEffect, useRef, useState } from "react";

import { fetchDetections, fetchEvents, fetchVessels, fetchVesselTrack } from "../api/client";
import type { ItemList } from "../api/types";
import { useApiData, type ApiData } from "../api/useApiData";
import { EventDetailPanel } from "../components/events/EventDetailPanel";
import { DETECTION_LIMIT, EVENT_LIMIT } from "../components/map/config";
import { DetectionTable } from "../components/map/DetectionTable";
import { hasPosition } from "../components/map/eventLayers";
import { MapLegend } from "../components/map/MapLegend";
import {
  SituationMap,
  type LayerVisibility,
  type SituationMapHandle,
} from "../components/map/SituationMap";
import { useDispositionChanges } from "../dispositions";

const LAYER_LABELS: Record<keyof LayerVisibility, string> = {
  vessels: "船舶",
  track: "軌跡",
  detections: "RF 偵測",
  events: "事件",
};

interface SourceStatusProps {
  label: string;
  source: ApiData<unknown>;
  /** 畫面上是否仍留有先前載入的資料 */
  stale: boolean;
}

function SourceError({ label, source, stale }: SourceStatusProps) {
  if (source.error === null) {
    return null;
  }
  return (
    <p role="alert">
      無法載入{label}：{source.error.message}
      {stale && <span> 以下為上次成功載入的資料。</span>}{" "}
      <button
        type="button"
        onClick={(event) => {
          // 按鈕隨即消失，先把焦點移到地圖欄（須可聚焦）才不會落到 body
          event.currentTarget.closest<HTMLElement>(".map-main")?.focus();
          source.reload();
        }}
      >
        重試{label}
      </button>
    </p>
  );
}

/** 空清單在地圖上沒有任何東西，不算留有舊資料 */
function hasItems(list: ItemList<unknown> | null): boolean {
  return list !== null && list.items.length > 0;
}

/** 僅適用於超量時保留最新資料的來源 */
function truncation(label: string, shown: number, total: number) {
  if (total <= shown) {
    return null;
  }
  return (
    <p>
      {label}：顯示最近 {shown}／共 {total} 筆
    </p>
  );
}

function listTruncation<T>(label: string, list: ItemList<T> | null) {
  return list === null ? null : truncation(label, list.items.length, list.total);
}

/** 船舶清單依 MMSI 排序，超量時省略的不是較舊的資料，措辭須與其他來源區分 */
function vesselTruncation<T>(list: ItemList<T> | null) {
  if (list === null || list.total <= list.items.length) {
    return null;
  }
  return (
    <p>
      船舶：依 MMSI 排序僅顯示前 {list.items.length}／共 {list.total} 艘
    </p>
  );
}

// 固定的空陣列參照，避免尚無資料時每次 render 都重建圖層
const NONE: never[] = [];

export function MapPage() {
  const [visibility, setVisibility] = useState<LayerVisibility>({
    vessels: true,
    track: true,
    detections: true,
    events: true,
  });
  const [mmsi, setMmsi] = useState<string | null>(null);
  // 每次選取都是新物件，重選同一事件時焦點仍會移到明細
  const [selection, setSelection] = useState<{ eventId: string } | null>(null);
  const eventId = selection?.eventId ?? null;
  const mapRef = useRef<SituationMapHandle>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (selection !== null) {
      panelRef.current?.focus();
    }
  }, [selection]);

  function closePanel(closedId: string) {
    setSelection(null);
    mapRef.current?.focusEvent(closedId);
  }

  const vessels = useApiData("vessels", fetchVessels);
  const detections = useApiData("detections", (signal) =>
    fetchDetections({ limit: DETECTION_LIMIT }, signal),
  );
  const events = useApiData("events", (signal) => fetchEvents({ limit: EVENT_LIMIT }, signal));
  useDispositionChanges(events.reload);
  const track = useApiData(mmsi ?? "", async (signal) =>
    mmsi === null ? null : fetchVesselTrack(mmsi, {}, signal),
  );

  const sources = [vessels, detections, events];
  const loading = sources.some((source) => source.loading);
  const empty = sources.every((source) => source.data !== null && source.data.items.length === 0);
  const unpositioned = events.data?.items.filter((event) => !hasPosition(event)).length ?? 0;

  return (
    <section className="map-page">
      <div className="page-header">
        <div className="page-header-text">
          <h2>態勢地圖</h2>
        </div>
        <fieldset className="map-layers">
          <legend>圖層</legend>
          {(Object.keys(LAYER_LABELS) as (keyof LayerVisibility)[]).map((layer) => (
            <label key={layer} className="map-layer-toggle">
              <input
                type="checkbox"
                checked={visibility[layer]}
                onChange={(event) => {
                  const { checked } = event.target;
                  setVisibility((previous) => ({ ...previous, [layer]: checked }));
                }}
              />
              {LAYER_LABELS[layer]}
            </label>
          ))}
        </fieldset>
      </div>

      <div className="map-layout">
        <div className="map-main" role="group" aria-label="地圖與資料狀態" tabIndex={-1}>
          <div className="map-status-bar">
            <p role="status">{loading && "地圖資料載入中…"}</p>
            <SourceError label="船舶" source={vessels} stale={hasItems(vessels.data)} />
            <SourceError label="RF 偵測" source={detections} stale={hasItems(detections.data)} />
            <SourceError label="事件" source={events} stale={hasItems(events.data)} />
            <SourceError
              label="軌跡"
              source={track}
              stale={(track.data?.points.length ?? 0) > 0}
            />
            {empty && (
              <p className="empty-note">
                目前沒有可顯示的資料。若尚未匯入資料，請先匯入資料批次並執行管線。
              </p>
            )}
            <div className="map-meta-row">
              {vesselTruncation(vessels.data)}
              {track.data && truncation("軌跡", track.data.points.length, track.data.total)}
              {listTruncation("RF 偵測", detections.data)}
              {listTruncation("事件", events.data)}
              {unpositioned > 0 && (
                <p>
                  {unpositioned} 筆事件沒有位置，未顯示在地圖上；請至<a href="#/events">事件清單</a>查看。
                </p>
              )}
              {mmsi === null ? (
                <p className="map-track-hint">選取船舶即可顯示軌跡。</p>
              ) : (
                <p className="map-track-active">
                  已選取船舶 <strong>{mmsi}</strong>
                  {track.loading && "，軌跡載入中…"}
                  {track.data?.points.length === 0 && "，沒有可顯示的軌跡點。"}{" "}
                  <button
                    type="button"
                    onClick={() => {
                      // 按鈕隨即消失，先移走焦點才不會落到 body
                      mapRef.current?.focusVessel(mmsi);
                      setMmsi(null);
                    }}
                  >
                    清除軌跡
                  </button>
                </p>
              )}
            </div>
          </div>
          <SituationMap
            ref={mapRef}
            vessels={vessels.data?.items ?? NONE}
            track={track.data?.points ?? NONE}
            detections={detections.data?.items ?? NONE}
            events={events.data?.items ?? NONE}
            visibility={visibility}
            readyToFit={!loading}
            selectedMmsi={mmsi}
            selectedEventId={eventId}
            onSelectVessel={setMmsi}
            onSelectEvent={(selected) => setSelection({ eventId: selected })}
          />
          <div className="map-footer surface-card">
            <MapLegend />
            <DetectionTable detections={detections.data?.items ?? NONE} />
          </div>
        </div>
        {eventId !== null && (
          <div
            ref={panelRef}
            className="map-panel"
            role="group"
            aria-label="事件處置面板"
            tabIndex={-1}
          >
            <EventDetailPanel eventId={eventId} onClose={() => closePanel(eventId)} />
          </div>
        )}
      </div>
    </section>
  );
}
