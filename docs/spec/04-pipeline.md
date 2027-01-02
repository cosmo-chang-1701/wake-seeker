## 4. 五階段資料管線

> **歷史基線聲明**：本文件為 v1（M1–M4）凍結規格，保留原條文供歷史追溯；現行 M1–M8 實作請參閱 [升級進度紀錄](../upgrade-progress.md) 與對應現行文件（[資料管線與評估](../pipeline-and-evaluation.md)）。

每階段的輸入、輸出筆數與耗時寫入 `pipeline_runs`，各階段皆為獨立函式，支援失敗後單獨重跑且保持冪等。

1. **Landing**：原始 JSON 原文寫入 `raw_messages`（含來源、接收時間、內容雜湊）；嚴格 Append-only，不可修改或刪除。
2. **Normalize**：統一 UTC ISO8601 時間格式、座標精度與欄位命名；依站點時鐘偏移校正事件時間並留存校正量。
3. **Dedupe & Validate**：以「內容雜湊 + 來源」冪等去重；驗證必填欄位、座標範圍與航速航向合理性；不合格資料標記原因移入 `quarantine`（不丟棄）。
4. **Enrich & Correlate**：計算衍生特徵（距前一點距離、推估航速、距岸距離、訊號強度變化）；執行 RF 與 AIS 時空關聯（預設時間窗 ±120 秒、距離門檻依 `position_uncertainty_m` 動態調整）。
5. **Serve**：寫入查詢最佳化資料表並產出事件（`dark_target`、`ais_gap`、`implausible_jump`、`station_degraded`）。

### 資料品質報告
每批次產出統計：各來源接收筆數、重複數、補傳數、缺值數、隔離數、時間校正數、關聯成功率，並自動與 ground truth 對帳，若有差異須明示。
