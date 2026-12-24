# Harbor Signal Platform — 系統規格書

## 1. 系統定位與範圍

本機可執行的海事感測資料平台（全合成資料）：將模擬感測站回傳的原始訊號經由保存、清洗、正規化、品質檢核與跨來源關聯，轉換為態勢地圖與事件工作台，全流程可追溯、冪等且可重跑。

### v1 明確排除（Out-of-Scope）
- 外部串接：真實感測器、衛星、AIS 供應商、外部 API（系統必須免 API key 離線/本機運行）。
- 基礎設施：即時串流（Kafka / WebSocket）、Kubernetes、雲端部署、GPU 排程、公開 image 發布、向量資料庫。
- 應用與模型：帳號權限系統（以 demo 角色下拉選單模擬）、深度學習模型訓練（以規則式基線搭配可替換介面實作）。

## 2. 技術架構與部署

### Monorepo 結構
- `apps/web`：React + Vite + TypeScript（strict mode）+ Leaflet
- `apps/api`：Python 3.12 + FastAPI + Pydantic
- `apps/simulator`：Python 合成資料模擬器（固定亂數種子，確保確定性輸出）
- `data/ground_truth`：模擬器問題注入對帳檔
- `eval/`：評估腳本與報告輸出

### 資料庫與部署規範
- **資料庫**：PostgreSQL（Docker Compose 服務），以手寫 SQL migration 管理 schema，不引入 ORM；本機測試支援 SQLite 降級模式（SQL 需相容或明確區分）。
- **容器編排**：`docker compose up --build` 一鍵啟動 `web`、`api`、`db`。
  - `web`：多階段建置（Node build → nginx 靜態服務），nginx 將 `/api` 反向代理至 `api`；對外 port 預設 `8080`（可由 `.env` 的 `WEB_PORT` 覆寫）。
  - `api`：不直接對外暴露；提供 `GET /healthz`，待 healthcheck 通過後 `web` 才啟動。
  - 安全性與持久化：容器皆以非 root 使用者執行；資料庫使用 named volume。
- **地圖降級**：圖磚使用 OpenStreetMap；離線載入失敗時自動降級為座標格線背景並顯示提示，頁面不可崩潰。

## 3. 合成資料規格（Simulator）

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

## 4. 五階段資料管線

每階段的輸入、輸出筆數與耗時寫入 `pipeline_runs`，各階段皆為獨立函式，支援失敗後單獨重跑且保持冪等。

1. **Landing**：原始 JSON 原文寫入 `raw_messages`（含來源、接收時間、內容雜湊）；嚴格 Append-only，不可修改或刪除。
2. **Normalize**：統一 UTC ISO8601 時間格式、座標精度與欄位命名；依站點時鐘偏移校正事件時間並留存校正量。
3. **Dedupe & Validate**：以「內容雜湊 + 來源」冪等去重；驗證必填欄位、座標範圍與航速航向合理性；不合格資料標記原因移入 `quarantine`（不丟棄）。
4. **Enrich & Correlate**：計算衍生特徵（距前一點距離、推估航速、距岸距離、訊號強度變化）；執行 RF 與 AIS 時空關聯（預設時間窗 ±120 秒、距離門檻依 `position_uncertainty_m` 動態調整）。
5. **Serve**：寫入查詢最佳化資料表並產出事件（`dark_target`、`ais_gap`、`implausible_jump`、`station_degraded`）。

### 資料品質報告
每批次產出統計：各來源接收筆數、重複數、補傳數、缺值數、隔離數、時間校正數、關聯成功率，並自動與 ground truth 對帳，若有差異須明示。

## 5. 關聯、事件與 ML 介面

所有門檻與權重參數須外置於設定檔（附預設經驗值），禁止寫死於邏輯中。

### 關聯與事件規則
- **關聯信心值（0–1）**：由時空距離、訊號指紋歷史關聯度、航向一致性加權計算；等級為高（≥ 0.8）、中（0.5–0.8）、低（< 0.5）。
- **`dark_target`**：RF 事件於時空窗內無 AIS 候選且訊號強度高於門檻 → 產生「待確認」候選事件。
- **`ais_gap`**：船舶 AIS 中斷超過 30 分鐘且期間附近有 RF 偵測 → 產生事件並附中斷前後軌跡。
- **`implausible_jump`**：相鄰 AIS 推估航速超過船型上限 3 倍 → 標記事件，前端繪製軌跡時斷開連線，不自動修改座標。
- **事件處置與稽核**：操作員可標記「已確認 / 誤報 / 持續觀察」，記錄操作員角色、時間與備註並寫入稽核表；系統不自動處置。

### 機器學習模組介面
- **特徵工程**：由關聯結果產出特徵向量（訊號強度統計、出現頻率、移動模式、指紋相似度），存入 `features` 表並標記特徵版本。
- **分類器介面**：定義 `Classifier` protocol，輸入特徵向量，輸出類別（已知船舶 / 未知目標 / 雜訊）與機率；v1 實作規則式基線。
- **推論與評估**：每次推論寫入 `inference_records`（模型名稱、版本、特徵版本、輸出、耗時）；評估腳本依 ground truth 計算 `dark_target` 的 precision 與 recall。

## 6. REST API 規格

回應格式統一為 JSON；錯誤格式統一為 `{"error": {"code": "...", "message": "..."}}`。

| Method & Path | 說明 |
|---|---|
| `GET /healthz` | 健康檢查 |
| `POST /api/ingest/batch` | 匯入原始訊息批次，回傳 `batch_id` |
| `POST /api/pipeline/run` | 執行管線（可指定階段），回傳 `run_id` |
| `GET /api/pipeline/runs` | 查詢管線執行紀錄與各階段筆數 |
| `GET /api/quality/report?batch_id=` | 查詢批次資料品質報告與對帳結果 |
| `GET /api/vessels` | 查詢船舶清單與最新位置 |
| `GET /api/vessels/{mmsi}/track?from=&to=` | 查詢船舶軌跡（含品質標記） |
| `GET /api/events?status=&type=` | 查詢事件清單 |
| `POST /api/events/{id}/disposition` | 寫入事件處置與稽核紀錄 |
| `GET /api/stations` | 查詢感測站狀態與心跳 |
| `GET /api/models` | 查詢模型版本與推論統計 |
| `GET /api/dashboard/summary` | 查詢即時計算之總覽指標 |

## 7. 前端工作台規格

全介面使用台灣繁體中文，首頁即工作台（無行銷頁），頂部提供 demo 角色切換（值班操作員／資料工程師／系統管理員），所有數據由 API 即時計算並標示為合成數據。

1. **態勢總覽**：指標卡（監測船舶數、待確認事件、感測站健康、資料品質分數）、事件趨勢圖、待處理事件快速跳轉。
2. **態勢地圖**：Leaflet 呈現船舶最新位置、選取軌跡（跳變處斷線）、RF 偵測點與 `dark_target` 不確定範圍圈，支援圖層開關。
3. **事件清單**：類型與狀態篩選、展開證據鏈（關聯 RF、AIS 軌跡片段、信心值組成），支援直接處置與填寫備註。
4. **資料管線**：批次清單、各階段筆數與耗時、品質報告對帳結果、`quarantine` 隔離檢視、單階段重跑按鈕。
5. **系統狀態**：感測站心跳與時鐘偏移、模型版本與推論統計、合成數據評估報告（precision / recall）。

## 8. 里程碑與驗收標準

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