import type { DarkTargetLabel, EventDetails } from "../../api/types";
import { formatNumber, formatScore } from "./format";

const DARK_TARGET_LABELS: Record<DarkTargetLabel, string> = {
  known_vessel: "已知船舶",
  unknown_target: "未知目標",
  noise: "雜訊",
};

const EVIDENCE_BASIS_LABELS = {
  fingerprint: "射頻指紋相符",
  nearby: "位置鄰近",
} as const;

export function EventTypeDetails({ details }: { details: EventDetails }) {
  switch (details.kind) {
    case "dark_target":
      return (
        <>
          <dl className="dossier-facts">
            <dt>訊號強度</dt>
            <dd>{formatNumber(details.signal_strength_dbm, "dBm")}</dd>
            <dt>訊號強度門檻</dt>
            <dd>{formatNumber(details.threshold_dbm, "dBm")}</dd>
            <dt>搜尋距離門檻</dt>
            <dd>{formatNumber(details.gate_m, "公尺")}</dd>
            <dt>AIS 候選數</dt>
            <dd>{details.candidate_count}</dd>
            <dt>分類器建議類別</dt>
            <dd>{DARK_TARGET_LABELS[details.label]}（僅供參考，由人員判定）</dd>
            <dt>模型</dt>
            <dd>
              {details.model_name} {details.model_version}
            </dd>
          </dl>
          <div className="mt-3.5 overflow-x-auto">
            <table className="data-table">
              <caption>分類機率</caption>
              <thead>
                <tr>
                  <th scope="col">類別</th>
                  <th scope="col">機率</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(DARK_TARGET_LABELS).map(([label, text]) => (
                  <tr key={label}>
                    <th scope="row">{text}</th>
                    <td>{formatScore(details.probabilities[label as DarkTargetLabel])}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      );
    case "ais_gap":
      return (
        <>
          <dl className="dossier-facts">
            <dt>中斷時間長度</dt>
            <dd>{formatNumber(details.duration_s / 60, "分鐘")}</dd>
            <dt>中斷門檻</dt>
            <dd>{formatNumber(details.threshold_s / 60, "分鐘")}</dd>
          </dl>
          <div className="mt-3.5 overflow-x-auto">
            <table className="data-table">
              <caption>中斷期間採認為佐證的 RF 偵測</caption>
              <thead>
                <tr>
                  <th scope="col">偵測編號</th>
                  <th scope="col">raw_id</th>
                  <th scope="col">採認依據</th>
                </tr>
              </thead>
              <tbody>
                {details.evidence.map((item) => (
                  <tr key={item.raw_id}>
                    <td>{item.detection_id}</td>
                    <td className="font-mono text-[0.8125rem]">{item.raw_id}</td>
                    <td>{EVIDENCE_BASIS_LABELS[item.basis]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      );
    case "implausible_jump": {
      // 兩筆定位時間相同時算不出航速，判定依據是距離而非航速門檻
      const sameTime = details.implied_speed_kn === null;
      return (
        <dl className="dossier-facts">
          <dt>推估航速</dt>
          <dd>
            {sameTime
              ? "無法計算（兩筆定位時間相同）"
              : formatNumber(details.implied_speed_kn, "節")}
          </dd>
          {!sameTime && (
            <>
              <dt>跳變判定門檻（船型航速上限的倍數）</dt>
              <dd>{formatNumber(details.speed_limit_kn, "節")}</dd>
            </>
          )}
          <dt>位移距離</dt>
          <dd>{formatNumber(details.distance_m, "公尺")}</dd>
          <dt>經過時間</dt>
          <dd>{formatNumber(details.elapsed_s, "秒")}</dd>
          {sameTime && (
            <>
              <dt>跳變判定門檻（同時刻容許距離）</dt>
              <dd>
                {details.same_time_tolerance_m === null
                  ? "未記錄（事件仍成立時，重跑「服務與事件」階段後顯示）"
                  : formatNumber(details.same_time_tolerance_m, "公尺")}
              </dd>
            </>
          )}
        </dl>
      );
    }
    case "station_degraded":
      return (
        <dl className="dossier-facts">
          <dt>異常持續時間</dt>
          <dd>{formatNumber(details.duration_s / 60, "分鐘")}</dd>
          <dt>異常心跳數</dt>
          <dd>{details.abnormal_heartbeats}</dd>
          <dt>其中離線心跳數</dt>
          <dd>{details.offline_heartbeats}</dd>
          <dt>判定門檻（最少異常心跳數）</dt>
          <dd>{details.min_heartbeats}</dd>
          <dt>最高緩衝筆數</dt>
          <dd>{formatNumber(details.max_buffered_records, "筆")}</dd>
          <dt>恢復情形</dt>
          <dd>{details.recovered ? "已恢復" : "未觀測到恢復（心跳中斷或資料結束）"}</dd>
        </dl>
      );
  }
}
