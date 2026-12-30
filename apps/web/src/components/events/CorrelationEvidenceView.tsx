import type { CorrelationEvidence } from "../../api/types";
import { CONFIDENCE_LEVEL_LABELS, SCORE_COMPONENT_LABELS } from "../../labels";
import { formatNumber, formatScore, MISSING } from "./format";
import { RecordTraceView } from "./RecordTraceView";

function ComponentTable({ correlation }: { correlation: CorrelationEvidence }) {
  if (correlation.components.length === 0) {
    return (
      <p>
        {correlation.status === "unmatched"
          ? "沒有可配對的 AIS 候選，因此沒有信心值組成。"
          : "沒有信心值組成資料。"}
      </p>
    );
  }
  return (
    <div className="mt-2.5 overflow-x-auto">
      <table className="data-table">
        <caption>信心值組成</caption>
        <thead>
          <tr>
            <th scope="col">項目</th>
            <th scope="col">分數</th>
            <th scope="col">權重</th>
            <th scope="col">加權值</th>
          </tr>
        </thead>
        <tbody>
          {correlation.components.map((component) => (
            <tr key={component.name}>
              <th scope="row">{SCORE_COMPONENT_LABELS[component.name]}</th>
              <td>{formatScore(component.value)}</td>
              <td>{formatScore(component.weight)}</td>
              <td>{formatScore(component.value * component.weight)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** MMSI 為空不代表沒有歷史：未達信任門檻的歷史仍會影響指紋分數與分類機率 */
function fingerprintHistory(correlation: CorrelationEvidence): string {
  if (correlation.fingerprint_support === 0) {
    return MISSING;
  }
  const subject =
    correlation.fingerprint_mmsi === null
      ? "歷史紀錄未達信任門檻"
      : `MMSI ${correlation.fingerprint_mmsi}`;
  return `${subject}，${correlation.fingerprint_support} 筆，占比 ${formatScore(correlation.fingerprint_share)}`;
}

/** 心跳紀錄不是配對結果，不沿用配對欄位（MMSI、距離、信心值），避免誤讀 */
function HeartbeatEvidence({ correlation }: { correlation: CorrelationEvidence }) {
  const title = "感測站心跳紀錄";
  return (
    <article
      className="mb-3 rounded-[var(--radius-control)] border border-rule-subtle border-l-[3px] border-l-channel bg-hull px-3 py-2.5"
      aria-label={`${title} ${correlation.correlation_id}`}
    >
      <h5 className="m-0 mb-2 flex flex-wrap items-center gap-2 text-sm font-bold text-ink">
        {title}（{correlation.role === "subject" ? "事件主體" : "佐證"}）
        {!correlation.is_current && <span className="event-stale-badge">已失效</span>}
      </h5>
      <p className="mb-1.5 text-sm text-ink-muted">此類事件依感測站回報的心跳判定，不計算信心值。</p>
      {/* 異常區段可能跨批次，下方原始紀錄的起點不一定是整段的起點 */}
      <p className="mb-2 text-sm text-ink-muted">異常心跳數涵蓋整段異常期間，不限於本批次。</p>
      <dl className="dossier-facts">
        <dt>異常心跳數</dt>
        <dd>{correlation.candidate_count}</dd>
        <dt>本批次首筆異常至收尾心跳</dt>
        <dd>
          {formatNumber(
            correlation.time_delta_ms === null ? null : correlation.time_delta_ms / 60_000,
            "分鐘",
          )}
        </dd>
      </dl>
      <RecordTraceView title="本批次首筆異常心跳原始紀錄" trace={correlation.anchor} />
      {correlation.matched === null ? (
        <p>收尾心跳即為上列心跳，沒有另一筆可對照。</p>
      ) : (
        <RecordTraceView
          title="收尾心跳（恢復心跳，或最後一筆異常心跳）原始紀錄"
          trace={correlation.matched} />
      )}
    </article>
  );
}

export function CorrelationEvidenceView({ correlation }: { correlation: CorrelationEvidence }) {
  if (correlation.kind === "station_heartbeat") {
    return <HeartbeatEvidence correlation={correlation} />;
  }
  const isRfAis = correlation.kind === "rf_ais";
  const title = isRfAis ? "RF 與 AIS 關聯" : "AIS 前後定位連結";
  const level = correlation.confidence_level;

  return (
    <article
      className="mb-3 rounded-[var(--radius-control)] border border-rule-subtle border-l-[3px] border-l-channel bg-hull px-3 py-2.5"
      aria-label={`${title} ${correlation.correlation_id}`}
    >
      <h5 className="m-0 mb-2 flex flex-wrap items-center gap-2 text-sm font-bold text-ink">
        {title}（{correlation.role === "subject" ? "事件主體" : "佐證"}）
        {!correlation.is_current && <span className="event-stale-badge">已失效</span>}
      </h5>
      {!isRfAis && (
        <p className="mb-2 text-sm text-ink-muted">
          此筆連結同一船舶相鄰的兩筆 AIS 定位，不計算信心值。
        </p>
      )}
      <dl className="dossier-facts">
        <dt>配對狀態</dt>
        <dd>{correlation.status === "matched" ? "已配對" : "未配對"}</dd>
        <dt>MMSI</dt>
        <dd>{correlation.mmsi ?? MISSING}</dd>
        <dt>時間差</dt>
        <dd>{formatNumber(correlation.time_delta_ms, "ms")}</dd>
        <dt>距離差</dt>
        <dd>{formatNumber(correlation.distance_m, "公尺")}</dd>
        {isRfAis && (
          <>
            <dt>距離門檻</dt>
            <dd>{formatNumber(correlation.gate_m, "公尺")}</dd>
            <dt>候選數</dt>
            <dd>{correlation.candidate_count}</dd>
            <dt>信心值</dt>
            <dd>
              {formatScore(correlation.confidence)}
              {level !== null && `（${CONFIDENCE_LEVEL_LABELS[level]}）`}
            </dd>
            <dt>指紋歷史關聯</dt>
            <dd>
              {fingerprintHistory(correlation)}
            </dd>
          </>
        )}
      </dl>
      {isRfAis && <ComponentTable correlation={correlation} />}
      <RecordTraceView title={isRfAis ? "RF 偵測原始紀錄" : "定位原始紀錄"} trace={correlation.anchor} />
      {correlation.matched !== null && (
        <RecordTraceView
          title={isRfAis ? "配對的 AIS 原始紀錄" : "相鄰定位原始紀錄"}
          trace={correlation.matched}
        />
      )}
    </article>
  );
}
