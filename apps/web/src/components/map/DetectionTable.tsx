import { useState } from "react";

import type { Detection } from "../../api/types";
import { formatTime } from "../../labels";
import { formatPosition, MISSING } from "../events/format";
import { correlationResult } from "./detectionStates";

/** 偵測點的內容原本只在滑鼠提示框，以表格讓鍵盤與螢幕閱讀器也能取得 */
export function DetectionTable({ detections }: { detections: Detection[] }) {
  const [open, setOpen] = useState(false);
  if (detections.length === 0) {
    return null;
  }
  return (
    <details
      className="mt-3"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>以表格檢視 RF 偵測</summary>
      {/* 偵測點可達數百筆，收合時不建立列 */}
      {open && (
        <div className="mt-1.5 overflow-x-auto">
          <table className="data-table">
            <caption>RF 偵測</caption>
            <thead>
              <tr>
                <th scope="col">偵測編號</th>
                <th scope="col">時間</th>
                <th scope="col">感測站</th>
                <th scope="col">關聯結果</th>
                <th scope="col">指紋</th>
                <th scope="col">位置</th>
              </tr>
            </thead>
            <tbody>
              {detections.map((detection) => (
                <tr key={detection.raw_id}>
                  <th scope="row">{detection.detection_id}</th>
                  <td>{formatTime(detection.event_time)}</td>
                  <td>{detection.station_id}</td>
                  <td>{correlationResult(detection)}</td>
                  <td>{detection.fingerprint_id ?? MISSING}</td>
                  <td>{formatPosition(detection.lat, detection.lon)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </details>
  );
}
