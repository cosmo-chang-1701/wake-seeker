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
import { CorrelationEvidenceView } from "./CorrelationEvidenceView";
import { DispositionForm } from "./DispositionForm";
import { EventTypeDetails } from "./EventTypeDetails";
import { formatNumber, formatPosition, formatScore, MISSING } from "./format";
import "./events.css";

interface EventDetailPanelProps {
  eventId: string;
  /** 明細區塊本身，供父層移動焦點 */
  ref?: Ref<HTMLElement>;
  onClose: () => void;
}

function Summary({ detail }: { detail: EventDetail }) {
  return (
    <dl className="event-facts">
      <dt>事件編號</dt>
      <dd>{detail.event_id}</dd>
      <dt>類型</dt>
      <dd>{EVENT_TYPE_LABELS[detail.event_type]}</dd>
      <dt>狀態</dt>
      <dd>{EVENT_STATUS_LABELS[detail.status]}</dd>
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
    return <p>沒有相關的 AIS 軌跡片段。</p>;
  }
  return (
    <table className="event-table">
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
            <td>{point.raw_id}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** 三種比對結果與沒有快照都要明示，空白會讓人分不清是未變更還是無從比對 */
function EvidenceStatus({ record }: { record: DispositionRecord }) {
  if (record.evidence_json === null && !record.evidence_json_omitted) {
    return <span>未保存處置當下的證據</span>;
  }
  return (
    <>
      {record.evidence_changed === true && (
        <strong className="event-evidence-changed">處置後證據已變更</strong>
      )}
      {record.evidence_changed === false && <span>證據未變更</span>}
      {record.evidence_changed === null && <span>快照格式無法比對是否變更</span>}
      {record.evidence_json === null ? (
        <p>
          較舊處置的證據快照未隨明細回傳，目前無法在工作台檢視；快照仍保存於稽核紀錄，並未刪除。
        </p>
      ) : (
        <details className="event-evidence">
          <summary>處置當下的證據快照</summary>
          {/* 縮排僅供閱讀，儲存與回傳的原文不變 */}
          <pre>{JSON.stringify(JSON.parse(record.evidence_json), null, 2)}</pre>
        </details>
      )}
    </>
  );
}

function AuditTrail({ records, isCurrent }: { records: DispositionRecord[]; isCurrent: boolean }) {
  if (records.length === 0) {
    return <p>尚無處置紀錄。</p>;
  }
  return (
    <>
      {!isCurrent && <p>現行資料已不再支持此事件，下列處置是依先前的證據作成。</p>}
      <table className="event-table">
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
                <td>{formatTime(record.disposed_at)}</td>
                <td>{ROLE_LABELS[record.operator_role]}</td>
                <td>
                  {EVENT_STATUS_LABELS[record.previous_status]} →{" "}
                  {EVENT_STATUS_LABELS[record.new_status]}
                </td>
                <td className="event-note-text">{record.note === "" ? MISSING : record.note}</td>
              </tr>
              {/* 快照內容長，獨占整列才不會擠壓其他欄 */}
              <tr className="event-evidence-row">
                <td colSpan={4}>
                  <EvidenceStatus record={record} />
                </td>
              </tr>
            </Fragment>
          ))}
        </tbody>
      </table>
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
      {loading && <p role="status">事件明細載入中…</p>}
      {error !== null && (
        <div role="alert">
          <p>無法載入事件明細：{error.message}</p>
          {data === null && outcome !== null && <p>{describeOutcome(outcome, "load_error")}</p>}
          <button type="button" onClick={reload}>
            重試
          </button>
        </div>
      )}
      {data !== null && (
        <>
          <Summary detail={data} />
          <h4>判定依據</h4>
          <EventTypeDetails details={data.details} />
          {data.details.kind === "ais_gap" &&
            data.details.evidence_total > data.details.evidence.length && (
              <p>
                採認為佐證的 RF 偵測共 {data.details.evidence_total} 筆，上表僅列出前{" "}
                {data.details.evidence.length} 筆。
              </p>
            )}
          <h4>證據鏈</h4>
          {data.correlations.length === 0 && <p>沒有關聯紀錄。</p>}
          {data.correlations_total > data.correlations.length && (
            <p>
              關聯紀錄共 {data.correlations_total} 筆，僅回傳前 {data.correlations.length}{" "}
              筆（事件主體優先，其餘依時間由早到晚），其餘未顯示。
            </p>
          )}
          {data.correlations.map((correlation) => (
            <CorrelationEvidenceView key={correlation.correlation_id} correlation={correlation} />
          ))}
          {/* 感測站事件與船舶無關，顯示空的 AIS 軌跡會讓人誤以為缺資料 */}
          {data.event_type !== "station_degraded" && (
            <>
              <h4>AIS 軌跡片段</h4>
              <TrackFragment points={data.track_fragment} />
            </>
          )}
          <DispositionForm
            status={data.status}
            isCurrent={data.is_current}
            sending={sending !== undefined}
            stale={loading || error !== null}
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
          <h4>稽核軌跡</h4>
          <AuditTrail records={data.dispositions} isCurrent={data.is_current} />
        </>
      )}
    </>
  );
}

export function EventDetailPanel({ eventId, ref, onClose }: EventDetailPanelProps) {
  return (
    <section ref={ref} className="event-panel" aria-label="事件明細" tabIndex={-1}>
      <header className="event-panel-header">
        <h3>事件明細</h3>
        <button type="button" onClick={onClose}>
          關閉明細
        </button>
      </header>
      {/* 以事件編號為 key，切換事件時不可沿用上一筆的輸入與處置結果 */}
      <EventDetailBody key={eventId} eventId={eventId} />
    </section>
  );
}
