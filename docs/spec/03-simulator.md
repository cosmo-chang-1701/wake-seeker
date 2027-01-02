## 3. 合成資料規格（Simulator）

> **歷史基線聲明**：本文件為 v1（M1–M4）凍結規格，保留原條文供歷史追溯；現行 M1–M8 實作請參閱 [升級進度紀錄](../upgrade-progress.md) 與對應現行文件（[資料管線與評估](../pipeline-and-evaluation.md)）。

固定亂數種子生成 24 小時合成資料，涵蓋 3 座岸基感測站與約 40 艘船舶，同步輸出各類異常注入數量的 ground truth 對帳檔。

### 資料來源 Schema
- **AIS 軌跡**：`mmsi`, `timestamp`, `lat`, `lon`, `sog`（節）, `cog`（度）, `ship_type`, `station_id`
- **RF 偵測**：`event_id`, `timestamp`, `station_id`, `freq_mhz`, `signal_strength_dbm`, `estimated_lat`, `estimated_lon`, `position_uncertainty_m`, `fingerprint_id`（可為空）
- **感測站心跳**：`station_id`, `timestamp`, `status`（`online` / `degraded` / `offline`）, `clock_offset_ms`, `buffered_records`

### 必備異常注入與處理規則
| 異常類別 | 模擬注入方式 | 管線預期處理 |
|---|---|---|
| 重複上傳 | 同筆訊息重複 2–3 次 | 冪等去重，保留一筆並計數 |
| 補傳延遲 | 部分訊息延遲 10–60 分鐘到達 | 依事件時間排序，標記 `late_arrival` |
| 時間偏移 | 特定感測站時鐘偏移 +90 秒 | 依心跳 `clock_offset_ms` 校正並記錄校正量 |
| 缺值 | `lat` / `lon` 或 `sog` 為空 | 標記 invalid 移入 `quarantine`，不進關聯 |
| 格式不一致 | 時間戳混用 ISO8601 / epoch、座標精度不一 | 正規化為 UTC ISO8601 與統一座標精度 |
| AIS 消失 | 船舶 AIS 中斷 2 小時，期間仍有 RF 偵測 | 產生 `ais_gap` 事件 |
| 無 AIS 目標 | RF 偵測到無對應 AIS 之訊號源 | 產生 `dark_target` 候選事件 |
| 位置跳變 | 船舶位置瞬移 5 海里後跳回 | 標記 `implausible_jump` |
