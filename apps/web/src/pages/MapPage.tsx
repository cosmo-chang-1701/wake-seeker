import { useEffect, useMemo, useRef, useState } from "react";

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
import { formatTime } from "../labels";
import { StatusText } from "../components/StatusText";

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
        className="btn"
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

/** 取最舊者：部分來源重新載入失敗時，整體不可顯示為最新 */
function oldestRequestedAt(sources: ApiData<unknown>[]): number | null {
  const times = sources.flatMap((source) => source.requestedAt ?? []);
  return times.length === 0 ? null : Math.min(...times);
}

/** 以解析後的時間比較，字串格式（如小數秒）不一致時才不會排錯 */
function latestTime(values: string[]): string | null {
  return values.reduce<string | null>(
    (latest, value) =>
      latest === null || Date.parse(value) > Date.parse(latest) ? value : latest,
    null,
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

  function reloadAll() {
    for (const source of [vessels, detections, events, track]) {
      source.reload();
    }
  }

  const loadedAt = oldestRequestedAt([vessels, detections, events, track]);
  // 只在資料改變時重算，切換圖層等 render 不必再掃過全部項目
  const latestDataTime = useMemo(
    () =>
      latestTime([
        ...(vessels.data?.items.map((item) => item.last_event_time) ?? []),
        ...(detections.data?.items.map((item) => item.event_time) ?? []),
        ...(events.data?.items.map((item) => item.ended_at) ?? []),
        ...(track.data?.points.map((point) => point.event_time) ?? []),
      ]),
    [vessels.data, detections.data, events.data, track.data],
  );

  const sources = [vessels, detections, events];
  const loading = sources.some((source) => source.loading);
  const empty = sources.every((source) => source.data !== null && source.data.items.length === 0);
  const unpositioned = events.data?.items.filter((event) => !hasPosition(event)).length ?? 0;

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 border-b border-rule pb-3">
        <div className="min-w-0 flex-[1_1_14rem]">
          {/* 載入訊息併入標題列：該列高度由標題決定，訊息出現與否都不推動版面、不蓋住控制項，
              閒置時也不留空白；元素常駐，螢幕閱讀器才會朗讀內容變化 */}
          <div className="flex items-baseline gap-x-2">
            <h2 className="m-0 shrink-0 text-2xl leading-tight font-bold tracking-[-0.02em] text-ink">
              態勢地圖
            </h2>
            <StatusText className="m-0 text-sm whitespace-nowrap text-ink-muted">
              {loading && "地圖資料載入中…"}
            </StatusText>
          </div>
          {/* 不設為 live region：每次重新載入都朗讀時間會干擾操作 */}
          {loadedAt !== null && (
            <p className="mt-1 mb-0 text-sm text-ink-muted tabular-nums">
              {/* 只讓時間值不可斷行，避免「UTC」單獨落到下一行；標籤在窄螢幕仍可換行 */}
              地圖資料載入時間{" "}
              <span className="whitespace-nowrap">{formatTime(new Date(loadedAt).toISOString())}</span>
              {latestDataTime !== null && (
                <>
                  ；已載入合成資料最新時間{" "}
                  <span className="whitespace-nowrap">{formatTime(latestDataTime)}</span>
                </>
              )}
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {/* 載入中不停用，鍵盤操作的焦點才不會遺失；重複點擊只會取消前一次請求 */}
          <button type="button" className="btn" onClick={reloadAll}>
            重新載入
          </button>
          <fieldset className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1.5 rounded-[var(--radius-frame)] border border-rule bg-hull px-2.5 py-1.5">
            <legend className="float-left mr-1 px-1 text-[0.8125rem] font-semibold text-ink-muted">
              圖層
            </legend>
            {(Object.keys(LAYER_LABELS) as (keyof LayerVisibility)[]).map((layer) => (
              <label
                key={layer}
                className="inline-flex cursor-pointer select-none items-center gap-1.5 whitespace-nowrap rounded-[var(--radius-control)] border border-transparent bg-hull-wash px-2.5 py-1 text-sm font-medium text-ink transition-colors hover:border-rule-strong hover:bg-channel-soft has-[input:checked]:border-channel has-[input:checked]:bg-channel-soft has-[input:checked]:font-semibold has-[input:checked]:text-channel-hover"
              >
                <input
                  type="checkbox"
                  className="m-0"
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
      </div>

      <div className="flex flex-wrap items-start gap-4">
        <div
          className="map-main min-w-0 flex-[2_1_34rem] focus:outline-none"
          // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- 這裡不是表單欄位組，改用 <fieldset> 會改變版面與語意
          role="group"
          aria-label="地圖與資料狀態"
          tabIndex={-1}
        >
          <div className="mb-2.5 flex flex-col gap-1.5">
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
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 rounded-[var(--radius-control)] border border-rule bg-hull px-3 py-1.5 text-[0.8125rem] text-ink-muted tabular-nums">
              {vesselTruncation(vessels.data)}
              {track.data && truncation("軌跡", track.data.points.length, track.data.total)}
              {listTruncation("RF 偵測", detections.data)}
              {listTruncation("事件", events.data)}
              {unpositioned > 0 && (
                <p className="m-0">
                  {unpositioned} 筆事件沒有位置，未顯示在地圖上；請至<a href="#/events">事件清單</a>查看。
                </p>
              )}
              {mmsi === null ? (
                <p className="m-0">選取船舶即可顯示軌跡。</p>
              ) : (
                <p className="m-0 ml-auto inline-flex flex-wrap items-center gap-2 text-ink">
                  已選取船舶 <strong className="font-mono text-channel">{mmsi}</strong>
                  {track.loading && "，軌跡載入中…"}
                  {track.data?.points.length === 0 && "，沒有可顯示的軌跡點。"}{" "}
                  <button
                    type="button"
                    className="btn py-0.5 text-xs"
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
          <div className="surface-panel mt-3 px-4 py-3">
            <MapLegend />
            <DetectionTable detections={detections.data?.items ?? NONE} />
          </div>
        </div>
        {eventId !== null && (
          <div
            ref={panelRef}
            className="map-panel min-w-0 flex-[1_1_25rem] overflow-auto focus:outline-none lg:sticky lg:top-6 lg:max-h-[calc(100vh-3rem)] [scrollbar-width:thin]"
            // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- 這裡不是表單欄位組，改用 <fieldset> 會改變版面與語意
            role="group"
            aria-label="事件處置面板"
            tabIndex={-1}
          >
            <EventDetailPanel eventId={eventId} onClose={() => closePanel(eventId)} embedded />
          </div>
        )}
      </div>
    </section>
  );
}
