import type { StationList } from "../../api/types";
import type { ApiData } from "../../api/useApiData";
import { formatTime, REPORTED_STATUS_LABELS, STATION_HEALTH_LABELS } from "../../labels";
import { SourceStatus } from "./SourceStatus";

/** 偏移量的正負代表時鐘偏快或偏慢，正值也要明示符號 */
function formatOffset(value: number): string {
  return `${value > 0 ? "+" : ""}${value} ms`;
}

export function StationSection({ stations }: { stations: ApiData<StationList> }) {
  const { data } = stations;
  return (
    <section className="surface-panel px-5 py-4" aria-labelledby="system-stations">
      <h3 id="system-stations" className="m-0 mb-2.5 text-base font-bold text-ink">
        感測站
      </h3>
      <SourceStatus label="感測站狀態" source={stations} />
      {data !== null && data.items.length === 0 && (
        <p className="my-2 text-sm text-ink-muted">目前沒有感測站心跳資料。</p>
      )}
      {data !== null && data.items.length > 0 && (
        <>
          {data.reference_time !== null && (
            <p className="my-2 text-sm text-ink-muted tabular-nums">
              基準時間：{formatTime(data.reference_time)}
              。健康狀態與心跳逾時是相對於資料內最新的心跳判斷，而非目前時間。
            </p>
          )}
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">感測站</th>
                  <th scope="col">健康狀態</th>
                  <th scope="col">回報狀態</th>
                  <th scope="col">心跳逾時</th>
                  <th scope="col">最後心跳</th>
                  <th scope="col">時鐘偏移</th>
                  <th scope="col">緩衝筆數</th>
                  <th scope="col">心跳次數</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((station) => (
                  <tr key={station.station_id}>
                    <th scope="row">{station.station_id}</th>
                    <td>{STATION_HEALTH_LABELS[station.health]}</td>
                    <td>{REPORTED_STATUS_LABELS[station.reported_status]}</td>
                    <td>{station.is_stale ? "已逾時" : "未逾時"}</td>
                    <td>{formatTime(station.last_heartbeat_at)}</td>
                    <td>{formatOffset(station.reported_clock_offset_ms)}</td>
                    <td>{station.buffered_records}</td>
                    <td>{station.heartbeat_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
