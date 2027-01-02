## 8. 里程碑與驗收標準

> **歷史基線聲明**：本文件為 v1（M1–M4）凍結規格，保留原條文供歷史追溯；現行 M1–M8 實作請參閱 [升級進度紀錄](../upgrade-progress.md) 與對應現行文件。
> **演進摘要**：平台已完成 M1–M8 全部里程碑，CI 現已驗收全部 4 類事件（含 `station_degraded`）並驗證 6 張 append-only 表與網路邊界（詳見 [升級進度紀錄](../upgrade-progress.md)、[已知限制與持續整合](../limitations-and-ci.md)）。

### 里程碑（循序交付，每階段皆須可驗證）
| 階段 | 實作範圍 | 完成標準 |
|---|---|---|
| **M1** | 模擬器（含 8 類注入與 ground truth）、Landing、Normalize、Dedupe、Quarantine、品質報告 | 品質報告與 ground truth 完全對帳 |
| **M2** | 特徵工程、RF-AIS 關聯、3 類事件、規則式分類器、評估腳本 | 合成數據 precision ≥ 0.8、recall ≥ 0.8，評估可重跑 |
| **M3** | 全部 REST API、態勢地圖、事件清單、處置與稽核 | 地圖可點選事件完成處置，稽核紀錄可查 |
| **M4** | 態勢總覽、資料管線頁、系統狀態頁、Docker 一鍵啟動、README、CI | 全新環境 `docker compose up --build` 3 分鐘內可操作 |

### 最終驗收條件
1. 模擬器相同種子重跑，輸出資料與 ground truth 雜湊完全一致。
2. 同批次重複匯入，資料庫有效筆數不變（冪等），品質報告正確記錄重複數。
3. 品質報告之重複、補傳、缺值、時間校正、隔離筆數與 ground truth 注入數完全一致。
4. `dark_target` 與 `ais_gap` 對應注入目標，precision / recall 達 M2 門檻。
5. 任一事件可完整追溯：`event` → `correlation` → normalized record → `raw_messages` 原文。
6. 管線任一階段失敗後單獨重跑不產生重複資料。
7. 前端指標全由 API 即時計算無硬編碼，且介面清楚標示為合成數據。
8. `pytest` 涵蓋去重、時間校正、關聯信心、事件產生四項核心邏輯；前端 typecheck / build 通過；GitHub Actions CI 全綠。
