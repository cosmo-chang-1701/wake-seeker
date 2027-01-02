import { Fragment, useCallback, useEffect, useRef, useState, type Ref } from "react";

import { fetchEventDetail } from "../../api/client";
import type {
  DispositionRecord,
  DispositionStatus,
  EventDetail,
  TrackFragmentPoint,
} from "../../api/types";
import { useApiData } from "../../api/useApiData";
import {
  describeOutcome,
  mayHaveChanged,
  useDispositionResult,
  useDispositions,
  type DispositionOutcome,
} from "../../dispositions";
import { EVENT_STATUS_LABELS, EVENT_TYPE_LABELS, formatTime, ROLE_LABELS } from "../../labels";
import { LoadingStatus } from "../LoadingStatus";
import { DispositionForm } from "./DispositionForm";
import { EventTypeDetails } from "./EventTypeDetails";
import { formatNumber, formatPosition, formatScore, MISSING } from "./format";
import {
  EvidenceSnapshot,
  OmittedSnapshot,
  PagedCorrelations,
  PagedGapDetails,
  useFocusHandoff,
  type DetailFreshness,
} from "./OverflowEvidence";

interface EventDetailPanelProps {
  eventId: string;
  /** 明細區塊本身，供父層移動焦點 */
  ref?: Ref<HTMLElement>;
  onClose: () => void;
  /** 嵌入於地圖側欄時，由外層容器負責 sticky 與捲動 */
  embedded?: boolean;
}

function Summary({ detail }: { detail: EventDetail }) {
  return (
    <dl className="dossier-facts">
      <dt>事件編號</dt>
      <dd>{detail.event_id}</dd>
      <dt>類型</dt>
      <dd>
        <span className={`event-type-tag event-type-${detail.event_type}`}>
          {EVENT_TYPE_LABELS[detail.event_type]}
        </span>
      </dd>
      <dt>狀態</dt>
      <dd>
        <span className={`status-badge status-${detail.status}`}>
          {EVENT_STATUS_LABELS[detail.status]}
        </span>
      </dd>
      <dt>有效性</dt>
      <dd>{detail.is_current ? "有效" : "已失效"}</dd>
      <dt>開始時間</dt>
      <dd>{formatTime(detail.started_at)}</dd>
      <dt>結束時間</dt>
      <dd>{formatTime(detail.ended_at)}</dd>
      <dt>偵測時間</dt>
      <dd>{formatTime(detail.detected_at)}</dd>
      {/* 感測站事件與船舶無關，以感測站欄取代 MMSI */}
      {detail.station_id === null ? (
        <>
          <dt>MMSI</dt>
          <dd>{detail.mmsi ?? MISSING}</dd>
        </>
      ) : (
        <>
          <dt>感測站</dt>
          <dd>{detail.station_id}</dd>
        </>
      )}
      <dt>位置</dt>
      <dd>{formatPosition(detail.lat, detail.lon)}</dd>
      <dt>位置不確定範圍</dt>
      <dd>{formatNumber(detail.position_uncertainty_m, "公尺")}</dd>
      <dt>信心值</dt>
      <dd>{formatScore(detail.confidence)}</dd>
    </dl>
  );
}

function TrackFragment({ points }: { points: TrackFragmentPoint[] }) {
  if (points.length === 0) {
    return <p className="m-0 text-sm text-ink-muted">沒有相關的 AIS 軌跡片段。</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="data-table">
        <caption>事件前後的 AIS 定位</caption>
        <thead>
          <tr>
            <th scope="col">前後</th>
            <th scope="col">時間</th>
            <th scope="col">位置</th>
            <th scope="col">航速</th>
            <th scope="col">航向</th>
            <th scope="col">raw_id</th>
          </tr>
        </thead>
        <tbody>
          {points.map((point) => (
            <tr key={point.raw_id}>
              <td>{point.side === "before" ? "事件前" : "事件後"}</td>
              <td>{formatTime(point.event_time)}</td>
              <td>{formatPosition(point.lat, point.lon)}</td>
              <td>{formatNumber(point.sog, "節")}</td>
              <td>{formatNumber(point.cog, "度")}</td>
              <td className="font-mono text-[0.8125rem]">{point.raw_id}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** 三種比對結果與沒有快照都要明示，空白會讓人分不清是未變更還是無從比對 */
function EvidenceStatus({ record }: { record: DispositionRecord }) {
  // 新的處置會把較舊的快照改為省略；焦點在其上時交給明細。此處沒有自己的容器可接手
  const { handoff } = useFocusHandoff();
  if (record.evidence_json === null && !record.evidence_json_omitted) {
    return <span>未保存處置當下的證據</span>;
  }
  return (
    <>
      {record.evidence_changed === true && (
        <strong className="text-danger-ink">處置後證據已變更</strong>
      )}
      {record.evidence_changed === false && <span>證據未變更</span>}
      {record.evidence_changed === null && <span>快照格式無法比對是否變更</span>}
      {record.evidence_json === null ? (
        <OmittedSnapshot record={record} />
      ) : (
        <div ref={handoff}>
          <EvidenceSnapshot json={record.evidence_json} />
        </div>
      )}
    </>
  );
}

function AuditTrail({ records, isCurrent }: { records: DispositionRecord[]; isCurrent: boolean }) {
  if (records.length === 0) {
    return <p className="m-0 text-sm text-ink-muted">尚無處置紀錄。</p>;
  }
  return (
    <>
      {!isCurrent && (
        <p className="mb-2 text-sm text-ink-muted">
          現行資料已不再支持此事件，下列處置是依先前的證據作成。
        </p>
      )}
      <div className="overflow-x-auto">
        <table className="data-table">
          <caption>處置紀錄（新到舊）</caption>
          <thead>
            <tr>
              <th scope="col">時間</th>
              <th scope="col">角色</th>
              <th scope="col">狀態變更</th>
              <th scope="col">備註</th>
            </tr>
          </thead>
          <tbody>
            {records.map((record) => (
              <Fragment key={record.disposition_id}>
                <tr>
                  <td className="whitespace-nowrap">{formatTime(record.disposed_at)}</td>
                  <td className="whitespace-nowrap">{ROLE_LABELS[record.operator_role]}</td>
                  <td className="whitespace-nowrap">
                    {EVENT_STATUS_LABELS[record.previous_status]} →{" "}
                    {EVENT_STATUS_LABELS[record.new_status]}
                  </td>
                  <td className="whitespace-pre-wrap [overflow-wrap:anywhere]">
                    {record.note === "" ? MISSING : record.note}
                  </td>
                </tr>
                {/* 快照內容長，獨占整列才不會擠壓其他欄 */}
                <tr className="event-evidence-row">
                  <td colSpan={4} className="bg-hull-wash pt-1 pb-3 text-[0.8125rem]">
                    <EvidenceStatus record={record} />
                  </td>
                </tr>
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function EventDetailBody({ eventId }: { eventId: string }) {
  const { data, error, loading, reload } = useApiData(eventId, (signal) =>
    fetchEventDetail(eventId, signal),
  );
  const { pending, submit, notify } = useDispositions();
  const sending = pending.get(eventId);
  // 送出中重新開啟時帶回送出的內容，結果訊息所說的「輸入已保留」才成立
  const [reopened] = useState(sending !== undefined);
  const [choice, setChoice] = useState<DispositionStatus | null>(sending?.status ?? null);
  const [note, setNote] = useState(sending?.note ?? "");
  const [outcome, setOutcome] = useState<DispositionOutcome | null>(null);
  const undisplayed = useRef<DispositionOutcome | null>(null);

  const receive = useCallback(
    (result: DispositionOutcome) => {
      undisplayed.current = result;
      setOutcome(result);
      if (result.kind === "success") {
        setChoice(null);
        setNote("");
      } else if (result.kind === "conflict") {
        // 狀態已不同，需由人員看過新狀態後重新選擇；備註保留
        setChoice(null);
      }
      // 重新開啟的明細可能讀到寫入前的內容，不論結果都重新載入
      if (mayHaveChanged(result) || reopened) {
        reload();
      }
    },
    [reload, reopened],
  );
  useDispositionResult(eventId, receive);
  // 重新載入中或重載失敗時，畫面上的明細可能過期
  const freshness: DetailFreshness = loading ? "loading" : error !== null ? "failed" : "ready";
  const stale = freshness !== "ready";

  // 表單或錯誤訊息畫出後，結果才算讓人看到
  useEffect(() => {
    if (data !== null || error !== null) {
      undisplayed.current = null;
    }
  }, [outcome, data, error]);
  // 明細還沒載入完就被關閉時，改以通知呈現，結果才不會遺失
  useEffect(
    () => () => {
      if (undisplayed.current !== null) {
        notify(undisplayed.current);
      }
    },
    [notify],
  );

  return (
    <>
      <LoadingStatus loading={loading} text="事件明細載入中…" />
      {error !== null && (
        <div role="alert">
          <p>無法載入事件明細：{error.message}</p>
          {data !== null && <p>以下為上次成功載入的資料。</p>}
          {data === null && outcome !== null && <p>{describeOutcome(outcome, "load_error")}</p>}
          <button
            type="button"
            className="btn"
            onClick={(event) => {
              // 按鈕隨即消失，先把焦點移到事件明細（須可聚焦）才不會落到 body
              event.currentTarget.closest<HTMLElement>(".event-panel")?.focus();
              reload();
            }}
          >
            重試
          </button>
        </div>
      )}
      {data !== null && (
        <>
          <Summary detail={data} />
          <h4 className="mt-5 mb-2 border-t border-rule-subtle pt-3.5 text-sm font-bold text-ink">
            判定依據
          </h4>
          {data.details.kind === "ais_gap" ? (
            <PagedGapDetails
              eventId={eventId}
              details={data.details}
              version={data.data_version}
              detail={freshness}
              onReload={reload}
            />
          ) : (
            <EventTypeDetails details={data.details} />
          )}
          <h4 className="mt-5 mb-2 border-t border-rule-subtle pt-3.5 text-sm font-bold text-ink">
            證據鏈
          </h4>
          {data.correlations.length === 0 && (
            <p className="m-0 text-sm text-ink-muted">沒有關聯紀錄。</p>
          )}
          <PagedCorrelations
            eventId={eventId}
            correlations={data.correlations}
            total={data.correlations_total}
            version={data.data_version}
            detail={freshness}
            onReload={reload}
          />
          {/* 感測站事件與船舶無關，顯示空的 AIS 軌跡會讓人誤以為缺資料 */}
          {data.event_type !== "station_degraded" && (
            <>
              <h4 className="mt-5 mb-2 border-t border-rule-subtle pt-3.5 text-sm font-bold text-ink">
                AIS 軌跡片段
              </h4>
              <TrackFragment points={data.track_fragment} />
            </>
          )}
          <DispositionForm
            status={data.status}
            isCurrent={data.is_current}
            sending={sending !== undefined}
            stale={stale}
            outcome={outcome}
            choice={choice}
            note={note}
            onChoiceChange={setChoice}
            onNoteChange={setNote}
            onSubmit={(request) => {
              setOutcome(null);
              submit(eventId, request);
            }}
          />
          <h4 className="mt-5 mb-2 border-t border-rule-subtle pt-3.5 text-sm font-bold text-ink">
            稽核軌跡
          </h4>
          <AuditTrail records={data.dispositions} isCurrent={data.is_current} />
        </>
      )}
    </>
  );
}

export function EventDetailPanel({
  eventId,
  ref,
  onClose,
  embedded = false,
}: EventDetailPanelProps) {
  const containerClass = embedded
    ? "event-panel surface-panel px-5 py-4 focus:outline-none"
    : "event-panel surface-panel min-w-0 flex-[1_1_26rem] overflow-auto px-5 py-4 focus:outline-none lg:sticky lg:top-6 lg:max-h-[calc(100vh-3rem)] [scrollbar-width:thin]";
  return (
    <section ref={ref} className={containerClass} aria-label="事件明細" tabIndex={-1}>
      <header className="sticky top-0 z-10 -mx-5 -mt-4 mb-3.5 flex items-center justify-between gap-4 border-b border-rule bg-hull-wash px-5 py-3">
        <h3 className="m-0 text-[1.0625rem] font-bold text-ink">事件明細</h3>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          關閉明細
        </button>
      </header>
      {/* 以事件編號為 key，切換事件時不可沿用上一筆的輸入與處置結果 */}
      <EventDetailBody key={eventId} eventId={eventId} />
    </section>
  );
}
