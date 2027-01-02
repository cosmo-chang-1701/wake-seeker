# REST API 與處置規格

← 返回 [README](../README.md)

## REST API

路徑以 `/api` 開頭者以及 `/healthz` 由 `web` 服務反向代理到後端（其中 WebSocket 端點 `WS /api/ws/events` 透過 `location = /api/ws/events` 以 HTTP/1.1 + `Upgrade`/`Connection` 轉發）。HTTP 回應為 JSON。完整機器可讀契約見 [apps/api/openapi.json](../apps/api/openapi.json)，涵蓋全部 56 條路徑／57 個 HTTP 操作；惟下列兩項刻意不在 OpenAPI HTTP 契約內：

- `X-Actor-Role` 標頭直接自 `Request.headers` 讀取，不宣告為 OpenAPI `in: "header"` 參數；因為前端型別產生器 [generate-api-types.mjs](../apps/web/scripts/generate-api-types.mjs) 僅允許 `query`／`path` 參數以維持嚴格契約檢查。
- `WS /api/ws/events` 為 WebSocket 端點，不在 OpenAPI HTTP 規格內（見下方 [WebSocket 即時事件](#websocket-即時事件ws-apiwsevents)）。

標示「擴充」的九個端點不在 [docs/spec/06-rest-api.md](spec/06-rest-api.md) 的清單中。

### 核心管線、資料查詢與處置（M1–M4）

| 方法與路徑 | 說明 | 參數 |
|---|---|---|
| `GET /healthz` | 存活檢查（經 `web` 代理，僅檢查行程存活，不查資料庫） | |
| `GET /readyz`（擴充） | 就緒檢查（僅在 `api` 服務上，`web` 不代理，回 404）；開新連線執行 `SELECT 1`（單一探測名額序列化，語句與鎖等待期限 2 秒、連線期限 5 秒），失敗回 503 `database_unavailable` | |
| `POST /api/ingest/batch` | 匯入原始訊息批次（只做落地），回傳 `batch_id` | 內容為 JSONL，`Content-Type: application/x-ndjson`，上限 50 MiB；`source_name`（選填，預設 `"api-upload"`，上限 200 字元） |
| `POST /api/pipeline/run` | 對已匯入的批次執行管線，回傳 `run_id` | JSON：`batch_id`、`stage`（選填） |
| `GET /api/pipeline/runs` | 管線執行紀錄與各階段筆數、耗時；失敗訊息僅回傳可公開的內容 | `batch_id`、`limit`（1–200，預設 20）、`offset` |
| `GET /api/batches`（擴充） | 已匯入批次與各階段最新狀態（`success`、`failed`、`stale`、`not_run`），新者在前 | `limit`（1–200，預設 20）、`offset` |
| `GET /api/quality/report` | 批次品質報告與對帳結果；另含 `data_mode`、`rf_available`、`unavailable_event_types`、`stale_count`、`expired_count` 五個欄位 | `batch_id`（必填） |
| `GET /api/evaluation/report`（擴充） | 單一批次的事件偵測評估（合成資料）：各事件類型的 TP、FP、FN、precision、recall 與是否達門檻；沒有對帳檔時 `status` 為 `no_ground_truth`，舊版對帳檔沒有站台標籤時不列 `station_degraded` | `batch_id`（必填） |
| `GET /api/vessels` | 船舶清單與最新位置，依 MMSI 排序 | `limit`（1–5000，預設 5000）、`offset` |
| `GET /api/vessels/{mmsi}/track` | 船舶軌跡（含品質標記） | `from`、`to`、`limit`（1–5000，預設 5000） |
| `GET /api/detections`（擴充） | RF 偵測與其關聯結果 | `from`、`to`、`correlation_status`、`limit`（1–5000，預設 500）、`offset` |
| `GET /api/events` | 事件清單 | `status`、`type`、`batch_id`、`include_superseded`、`limit`（1–1000，預設 200）、`offset` |
| `GET /api/events/{event_id}`（擴充） | 事件明細：判定依據、關聯紀錄與原始訊息、軌跡片段、稽核紀錄 | |
| `GET /api/events/{event_id}/correlations`（擴充） | 分頁讀取事件的關聯紀錄與原始訊息，排序與事件明細相同，回傳 `items`、`total`、`data_version` | `limit`（1–200，預設 200）、`offset` |
| `GET /api/events/{event_id}/evidence`（擴充） | 分頁讀取 `ais_gap` 事件的佐證清單，排序與 `details.evidence` 相同，回傳 `items`、`total`、`data_version`；其他事件類型 `total` 為 0 | `limit`（1–200，預設 200）、`offset` |
| `GET /api/events/{event_id}/dispositions/{disposition_id}`（擴充） | 單筆處置紀錄，有快照者一律附 `evidence_json`；紀錄不屬於該事件時回 404 `disposition_not_found` | |
| `POST /api/events/{event_id}/disposition` | 寫入人工處置與稽核紀錄（成功回 201） | JSON：`status`、`expected_status`、`operator_role`、`note` |
| `GET /api/stations` | 感測站狀態與心跳 | |
| `GET /api/models` | 模型版本與推論統計（欄位定義見[指標定義](#指標定義api)） | |
| `GET /api/dashboard/summary` | 即時計算的總覽指標 | |
| `GET /api/quarantine`（擴充） | 隔離資料、原因與原始訊息 | `batch_id`、`limit`（1–500，預設 100）、`offset` |

事件資料含 `station_id`（僅 `station_degraded` 事件有值，其 `mmsi` 為 `null`）；`lat`、`lon` 可能為 `null`（站台未列於座標設定時）。

`from`、`to` 為含時區的 ISO 8601 時間，兩端皆含。`stage` 可為 `normalize`、`dedupe_validate`、`enrich_correlate`、`serve`；省略時依序執行這四個階段，指定單一階段時，回應的 `stale_stages` 列出之後必須接著重跑的階段。

列舉值：

- `operator_role`：`duty_operator`（值班操作員）、`data_engineer`（資料工程師）、`system_admin`（系統管理員）。
- `correlation_status`：`matched`（已關聯到 AIS）、`unmatched`（未關聯）。
- 處置的 `status`：`confirmed`、`false_positive`、`monitoring`；`expected_status` 另可為 `pending`。

`GET /api/quality/report` 新增欄位說明：

- `data_mode`：`"synthetic"` 或 `"live"`（預設 `"synthetic"`）。
- `rf_available`：此模式／資料是否具備 RF 偵測資料（布林值，預設 `true`）。
- `unavailable_event_types`：目前模式無法產出的事件類型清單（預設 `[]`）。
- `stale_count`：逾時（stale）資料筆數（預設 `0`）。
- `expired_count`：過期（expired）資料筆數（預設 `0`）。

### AIS 資料來源與模式切換（M5 前置）

所有端點皆不發出外部網路請求；持久化模式切換由 `X-Actor-Role` 控管（見 [X-Actor-Role RBAC 權限矩陣](#x-actor-role-rbac-權限矩陣)）。

| 方法與路徑 | 說明 | 參數／請求本文 |
|---|---|---|
| `GET /api/ais-sources/status` | 查詢目前持久化模式與來源路由狀態快照 | 無 |
| `POST /api/ais-sources/mode` | 切換持久化 AIS 資料模式並寫入 `ais_mode_audit_log`；僅允許 `operator`、`approver`、`admin`，缺漏／無效或 `viewer` 會寫入 `permission_denied` 紀錄並回 403 `permission_denied` | JSON：`mode`（必填，`synthetic`／`live`）、`actor`（預設 `"web-user"`，1–128 字元）、`reason`（預設 `""`，上限 500 字元） |
| `GET /api/ais-sources/coverage` | 查詢各來源區域覆蓋網格 | 無 |
| `GET /api/ais-sources/regions` | 列出預設具名海域與邊界框 | 無 |
| `GET /api/ais-sources/audit` | 查詢來源自動切換稽核紀錄（`items`）與模式切換稽核紀錄（`mode_audit`，取自 `ais_mode_audit_log`） | 無 |

### 航跡本體與身分關聯（M5）

識別碼格式：`track_id` 符合 `^trk-[0-9a-f]{16}$`、`lineage_id` 符合 `^lin-[0-9a-f]{16}$`、`association_id` 符合 `^asc-[0-9a-f]{16}$`、`detection_id` 符合 `^det-[0-9a-f]{16}$`、`batch_id` 符合 `^batch-[0-9a-f]{16}$`。

| 方法與路徑 | 說明 | 參數／請求本文 |
|---|---|---|
| `POST /api/ontology/sync` | 依已匯入批次同步發射源、站台、偵測、航跡、關聯建議與事件連結 | JSON：`batch_id`（必填）、`actor`（預設 `"operator:ontology_sync"`，1–120 字元）、`reference_now`（選填，上限 64 字元） |
| `GET /api/ontology/tracks` | 列出航跡摘要清單 | Query：`status`（`tentative`／`confirmed`／`coasting`／`closed`）、`include_closed`（預設 `false`）、`limit`（1–1000，預設 200）、`offset` |
| `POST /api/ontology/tracks/merge` | 合併兩條航跡並寫入可逆系譜事件（`track_lineage_events`） | JSON：`primary_track_id`、`secondary_track_id`、`actor`（1–120 字元）、`reason`（1–500 字元）、`confidence`（選填，0.0–1.0） |
| `GET /api/ontology/tracks/{track_id}` | 查詢單一航跡明細（含不確定性橢圓、偵測、連結事件、關聯建議與系譜紀錄） | Path：`track_id` |
| `GET /api/ontology/tracks/{track_id}/timeline` | 查詢航跡事件時間軸 | Path：`track_id` |
| `POST /api/ontology/tracks/{track_id}/status` | 變更航跡狀態並寫入系譜事件；不合法轉移回 409 `invalid_track_transition` | Path：`track_id`；JSON：`new_status`（`tentative`／`confirmed`／`coasting`／`closed`）、`actor`（1–120 字元）、`reason`（1–500 字元）、`confidence`（選填，0.0–1.0） |
| `POST /api/ontology/tracks/{track_id}/split` | 將指定偵測點拆分為新航跡並寫入系譜事件 | Path：`track_id`；JSON：`detection_ids`（`det-*` 陣列）、`actor`（1–120 字元）、`reason`（1–500 字元）、`confidence`（選填，0.0–1.0） |
| `POST /api/ontology/lineage/{lineage_id}/revert` | 還原指定系譜事件（新增反向系譜紀錄，不修改既有紀錄） | Path：`lineage_id`；JSON：`actor`（1–120 字元）、`reason`（1–500 字元） |
| `GET /api/ontology/associations` | 列出 AIS↔RF 身分關聯建議 | Query：`status`（`suggested`／`confirmed`／`rejected`）、`track_id`、`limit`（1–1000，預設 200）、`offset` |
| `POST /api/ontology/associations/{association_id}/decision` | 人工裁決身分關聯建議 | Path：`association_id`；JSON：`decision`（`confirmed`／`rejected`）、`actor`（1–120 字元）、`reason`（1–500 字元） |
| `GET /api/ontology/emitters` | 列出 RF 發射源指紋資料 | Query：`limit`（1–1000，預設 200）、`offset` |
| `GET /api/ontology/assets` | 列出民用處置資源清單（含合成標記） | Query：`limit`（1–1000，預設 200）、`offset` |

### 融合特徵、預測與風險評分（M6）

| 方法與路徑 | 說明 | 參數／請求本文 |
|---|---|---|
| `GET /api/fusion/feature-dictionary` | 查詢融合特徵字典、版本與 `full`／`ais_only`／RF 特徵清單 | 無 |
| `POST /api/fusion/evaluate` | 以合成資料執行邏輯迴歸與規則基線比較評估 | JSON：`split_mode`（`by_vessel`／`by_time`）、`mode`（`full`／`ais_only`）、`seed`（0–1000000，預設 42）、`sample_count`（20–2000，預設 240）、`test_fraction`（0.05–0.95，驗證器要求嚴格 `0.05 < x < 0.95`，預設 0.3）、`fp_cost`（0.0–1000.0，驗證器要求嚴格 `> 0.0`，預設 1.0）、`fn_cost`（0.0–1000.0，驗證器要求嚴格 `> 0.0`，預設 2.0）、`l2_lambda`（0.0–10.0，預設 0.05）、`learning_rate`（0.0–2.0，驗證器要求嚴格 `> 0.0`，預設 0.2）、`epochs`（10–2000，預設 250）；上述浮點參數皆須為有限數值 |
| `POST /api/fusion/predict-track` | 執行短期航跡預測與 coasting 評估，可選擇落地保存預測點 | JSON：`lat`、`lon`、`sog_kn`（0–100）、`cog_deg`（0–360）、`position_at`、`source`（皆必填）；選填：`station`、`age_s`、`uncertainty_m`（預設 300.0）、`track_id`、`mmsi`、`horizons_s`、`speed_sigma_kn`（預設 1.5）、`drift_sigma_m_per_min`（預設 40.0）、`now`、`coasting_threshold_s`（0.0–86400.0，驗證器要求嚴格 `> 0.0` 且為有限數值，預設 1800.0）、`persist`（預設 `false`） |
| `POST /api/fusion/analyze-risk` | 執行單筆融合風險評分與貢獻因子說明，可選擇寫入 `fusion_inference_records` | JSON：`data_mode`（`synthetic`／`live`）、`rf_available`、`source`、`position_at`、`features`（16 項數值／`null` 特徵物件）（皆必填）；選填：`station`、`age_s`、`track_id`、`mmsi`、`fp_cost`（0.0–1000.0，驗證器要求嚴格 `> 0.0` 且為有限數值，預設 1.0）、`fn_cost`（0.0–1000.0，驗證器要求嚴格 `> 0.0` 且為有限數值，預設 2.0）、`high_margin`（0.0–0.5，預設 0.2）、`persist`（預設 `false`） |
| `GET /api/fusion/inferences` | 查詢已保存之融合風險推論稽核紀錄 | Query：`limit`（1–1000，預設 100）、`offset` |

### 決策工作流與 RBAC（M7）

識別碼格式：`case_id` 符合 `^cas-[0-9a-f]{16}$`、`plan_id` 符合 `^pln-[0-9a-f]{16}$`、`task_id` 符合 `^tsk-[0-9a-f]{16}$`。除 `GET /api/workflow/rbac/matrix`（未帶 `X-Actor-Role` 時仍回 200；若帶入無效值則回 403 `permission_denied`）外，其餘端點皆須於請求標頭帶入有效的 `X-Actor-Role`，權限不足或標頭無效／缺漏時寫入 `workflow_audit_log`（`permission_denied`）並回 403 `permission_denied`。

| 方法與路徑 | 說明 | 參數／請求本文 |
|---|---|---|
| `GET /api/workflow/rbac/matrix` | 查詢 4 種 RBAC 角色與全部 13 項權限對照矩陣 | 無（選填 `X-Actor-Role` 供驗證） |
| `POST /api/workflow/cases` | 建立工作流案件（成功回 201） | JSON：`actor`、`title`（1–200 字元）、`severity`（`low`／`medium`／`high`）、`source`（皆必填）；選填：`event_id`、`track_id`、`assignee`、`lat`、`lon`、`station`、`position_at`、`age_s`、`sla_due_at` |
| `GET /api/workflow/cases` | 列出工作流案件清單 | Query：`status`（`new`／`triaged`／`assigned`／`monitoring`／`resolved`／`dismissed`）、`severity`（`high`／`medium`／`low`）、`escalated_only`（預設 `false`）、`limit`（1–1000，預設 100）、`offset` |
| `POST /api/workflow/cases/escalate-sla` | 掃描並升級超過 SLA 時限之案件 | JSON：`actor`（必填）；選填：`now`、`reason`（上限 500 字元） |
| `GET /api/workflow/cases/{case_id}` | 查詢案件明細（含案件、行動方案、任務與稽核紀錄） | Path：`case_id` |
| `POST /api/workflow/cases/{case_id}/transition` | 執行案件狀態轉移（支援樂觀鎖 `expected_status`） | Path：`case_id`；JSON：`actor`、`target_status`（`triaged`／`assigned`／`monitoring`／`resolved`／`dismissed`）、`reason`（皆必填）；選填：`expected_status`、`assignee`、`dismissal_reason_code`（`false_alarm`／`known_traffic`／`sensor_artifact`／`duplicate_event`／`other`） |
| `POST /api/workflow/cases/{case_id}/plans/recommend` | 依權重產生民用行動方案（COA）建議 | Path：`case_id`；JSON：`actor`（必填）、`weights`（選填：`coverage_weight` 預設 0.35、`speed_weight` 預設 0.25、`cost_weight` 預設 0.2、`risk_weight` 預設 0.2） |
| `POST /api/workflow/plans/{plan_id}/approve` | 核准行動方案並建立對應任務（依 `approval_level` 檢查 `coa:approve_low`/`medium`/`high`） | Path：`plan_id`；JSON：`actor`、`reason`（皆必填）；選填：`assignee` |
| `POST /api/workflow/plans/{plan_id}/reject` | 駁回行動方案 | Path：`plan_id`；JSON：`actor`、`reason`（皆必填） |
| `POST /api/workflow/tasks/{task_id}/execution` | 更新任務執行狀態與結果摘要（需 `task:execute` 權限） | Path：`task_id`；JSON：`actor`、`status`（`draft`／`approved`／`in_progress`／`completed`／`cancelled`）、`result_summary`（1–500 字元）（皆必填）；選填：`assignee` |
| `GET /api/workflow/audit` | 查詢工作流稽核紀錄（`workflow_audit_log`） | Query：`case_id`、`action`（`case_created`／`status_transition`／`sla_escalated`／`plan_proposed`／`plan_approved`／`plan_rejected`／`task_execution_updated`／`permission_denied`）、`limit`（1–1000，預設 100）、`offset` |

### 情境重播與統一稽核（M8）

| 方法與路徑 | 說明 | 參數／請求本文 |
|---|---|---|
| `POST /api/replay/run` | 執行可重現之合成情境重播與分層評估指標報告 | JSON：`seed`（預設 42）、`sample_count`（10–1000，預設 120）、`fp_cost`（0.01–1000.0，預設 1.0）、`fn_cost`（0.01–1000.0，預設 2.0）、`coa_weights`（選填）、`use_ml`（預設 `true`） |
| `POST /api/replay/ab-compare` | 執行兩組閾值與 COA 權重之 A/B 比較評估 | JSON：`seed`（預設 42）、`sample_count`（10–1000，預設 120）、`threshold_a`（0.05–0.95，預設 0.35）、`threshold_b`（0.05–0.95，預設 0.65）、`coa_weights_a`（選填）、`coa_weights_b`（選填） |
| `GET /api/audit/events` | 跨五張稽核表整合查詢並依 `X-Actor-Role` 套用遮罩（缺省 fail-closed 為 `viewer`；非法標頭回 403 `permission_denied`） | Query：`table_filter`（`all`／`workflow_audit_log`／`event_dispositions`／`track_lineage_events`／`fusion_inference_records`／`ais_mode_audit_log`，預設 `all`）、`limit`（1–1000，預設 100）、`offset` |

### WebSocket 即時事件（`WS /api/ws/events`）

`WS /api/ws/events` 不屬於 OpenAPI HTTP 契約，經由 `web` 服務 nginx（`location = /api/ws/events`，HTTP/1.1 + `Upgrade`/`Connection`）反向代理至後端。

- **Host 安全檢查**：若 WebSocket 交握的 `Host` 標頭不在允許清單，`HostGuardMiddleware` 在接受連線前直接以 WebSocket close code `1008`（違反政策）關閉連線，不回傳 JSON 錯誤本文。
- **訊息格式（`RealtimeEventMessage`）**：伺服器推送之 JSON 物件包含以下欄位：
  - `event_type`：`heartbeat`、`situation_update`、`freshness_alert` 或 `workflow_update`。
  - `timestamp`：訊息產生時間。
  - `data_mode`：`synthetic` 或 `live`。
  - `source`：資料來源標籤。
  - `station`：站台識別碼（可能為 `null`）。
  - `position_at`：資料定位時間（可能為 `null`）。
  - `age_s`：資料年齡秒數（可能為 `null`）。
  - `staleness_level`：時效分層（`live`：`<= 900` 秒；`stale`：`<= 3600` 秒；其餘、缺失或負值為 `expired`）。
  - `payload_summary`：事件摘要字串。
- **連線與心跳互動**：
  - 連線建立後，伺服器立即傳送一筆 `event_type: "heartbeat"`、`payload_summary: "connected"` 訊息。
  - 客戶端送出文字訊息去除前後空白並轉小寫後若為 `ping`，伺服器回覆 `heartbeat`（`payload_summary: "pong"`）；其餘文字訊息回覆 `heartbeat`（`payload_summary: "ack"`）。

### `X-Actor-Role` RBAC 權限矩陣

工作流與模式切換透過 HTTP 標頭 `X-Actor-Role` 控管（不分大小寫、會去除前後空白），定義於 [apps/api/workflow/rbac.py](../apps/api/workflow/rbac.py)。

| 權限代碼 | `viewer` | `operator` | `approver` | `admin` |
|---|:---:|:---:|:---:|:---:|
| `workflow:read` | ✓ | ✓ | ✓ | ✓ |
| `workflow:triage` | | ✓ | ✓ | ✓ |
| `workflow:assign` | | ✓ | ✓ | ✓ |
| `workflow:monitor` | | ✓ | ✓ | ✓ |
| `workflow:resolve` | | ✓ | ✓ | ✓ |
| `workflow:dismiss` | | ✓ | ✓ | ✓ |
| `workflow:escalate` | | | ✓ | ✓ |
| `coa:propose` | | ✓ | ✓ | ✓ |
| `coa:approve_low` | | ✓ | ✓ | ✓ |
| `coa:approve_medium` | | | ✓ | ✓ |
| `coa:approve_high` | | | ✓ | ✓ |
| `task:execute` | | ✓ | | ✓ |
| `audit:read` | ✓ | ✓ | ✓ | ✓ |

職責分離與差異說明：

- **`operator` 與 `approver` 分工**：`operator` 僅能核准 `low` 等級行動方案並可回填任務執行結果（`task:execute`），不可執行 SLA 升級（`workflow:escalate`）或核准 `medium`／`high` 方案；`approver` 可核准 `low`／`medium`／`high` 方案並執行 SLA 升級，但**不可**回填任務執行結果。
- **AIS 模式切換**：`POST /api/ais-sources/mode` 允許 `operator`、`approver`、`admin`；`viewer` 或缺漏／非法標頭一律回 403 `permission_denied`。
- **與事件處置 `operator_role` 之差異**：`POST /api/events/{event_id}/disposition` 請求本文的 `operator_role`（`duty_operator`、`data_engineer`、`system_admin`）為處置紀錄欄位，與工作流／模式切換／統一稽核所使用的請求標頭 `X-Actor-Role`（`viewer`、`operator`、`approver`、`admin`）彼此獨立。

### 未知欄位拒絕（`extra="forbid"`）

目前共 7 個 schema 模組中的 24 個請求模型設定了 `ConfigDict(extra="forbid")`，請求本文含未定義欄位時一律回 422 `invalid_request`：

- `pipeline`（1）：`PipelineRunRequest`
- `events`（1）：`DispositionRequest`
- `ais_sources`（1）：`AisModeUpdateRequest`
- `fusion`（4）：`EvaluateRequest`、`PredictTrackRequest`、`FusionFeatureValues`、`AnalyzeRiskRequest`
- `ontology`（6）：`OntologySyncRequest`、`TrackStatusChangeRequest`、`TrackMergeRequest`、`TrackSplitRequest`、`LineageRevertRequest`、`AssociationDecisionRequest`
- `workflow`（8）：`CoaWeightsInput`、`CreateWorkflowCaseRequest`、`TransitionCaseRequest`、`EscalateSlaRequest`、`RecommendPlansRequest`、`ApprovePlanRequest`、`RejectPlanRequest`、`UpdateTaskExecutionRequest`
- `replay`（3）：`CoaWeightsReplayInput`、`ReplayRunRequest`、`AbCompareRequest`

### 處置範例

事件資料為合成資料。處置會寫入只能新增的稽核紀錄；`expected_status` 填查詢到的目前狀態。

```bash
# 1. 取得一筆待確認事件的 event_id
curl 'http://localhost:8080/api/events?status=pending&limit=1'

# 2. 寫入處置
curl -H 'Content-Type: application/json' \
  -d '{"status":"confirmed","expected_status":"pending","operator_role":"duty_operator","note":"合成資料示範"}' \
  http://localhost:8080/api/events/<event_id>/disposition
```

### 回應筆數上限

清單回應的 `total` 是符合條件的總筆數。

- `GET /api/vessels`：超過 `limit` 的船舶以 `offset` 取得。
- `GET /api/vessels/{mmsi}/track`：`total` 為時間範圍內的總點數；超量時保留最新的點。沒有 `offset`，較舊的點以 `from`、`to` 縮小時間範圍取得。
- `GET /api/events/{event_id}`：
  - `correlations` 至多 200 筆（事件主體優先，其餘依時間由早到晚），總數在 `correlations_total`；其餘以 `GET /api/events/{event_id}/correlations?offset=200` 起分頁讀取。
  - `ais_gap` 事件的 `details.evidence` 至多 199 筆，總數在 `details.evidence_total`；其餘以 `GET /api/events/{event_id}/evidence?offset=199` 起分頁讀取。
  - `dispositions` 全數回傳，但只有最新 20 筆附證據快照 `evidence_json`；較舊者該欄為 `null` 且 `evidence_json_omitted` 為 `true`，`evidence_changed` 仍照常比對，快照以 `GET /api/events/{event_id}/dispositions/{disposition_id}` 讀取。

工作台的事件明細以「載入更多」接上其餘關聯紀錄與佐證，以「載入快照」讀取未附上的證據快照。

事件明細與兩個分頁端點的回應含 `data_version`（最近一次成功管線階段的序號）。分頁讀取是個別的請求，版本與明細不同代表其間管線執行過，即使編號與總數相同也不可併列；工作台此時不接上該頁，改為要求重新載入明細。

這項版本檢查與快照大小的限制見[已知限制](limitations-and-ci.md#管線與執行)。

### 服務限制與逾時

- 上傳：上限 50 MiB，每個 `api` 行程同時只接收一個；讀完上傳內容的期限 60 秒。經 `web` 時，nginx 先收完整個內容才轉給 `api`，這 60 秒只涵蓋 nginx 到 `api` 的傳送；直接連 `api`（或經前端開發伺服器）時則涵蓋呼叫端的整個上傳。
- 資料庫連線：每個 `api` 行程至多同時使用 20 個請求連線，超出的請求排隊等待。
- PostgreSQL：API 請求的語句期限 30 秒、鎖等待期限 10 秒；匯入與管線執行不限語句時間，鎖等待期限仍適用。建立連線期限 5 秒（資料庫網址或 `PG*` 環境變數有指定時以指定值為準）。SQLite 沒有語句期限，鎖等待 5 秒。
- `web`：連到 `api` 的期限 5 秒，等待回應的期限 300 秒。超過 300 秒時回 504 `upstream_timeout`（訊息：「後端處理逾時，操作可能仍在執行；重送前請先確認結果。」），管線可能仍在執行並完成；重跑前先查看執行紀錄（資料管線頁或 `GET /api/pipeline/runs`）。尚未結束的階段不會出現在紀錄中，因此執行中的紀錄也可能顯示為成功；完整執行須看到 `serve` 才算完成。仍在執行時再送出會回 409 `pipeline_busy`。
- 未知路徑：前端採 hash 路由，只有根路徑 `/` 回傳 `index.html`；經 `web` 存取 `/api/` 以外的未知路徑（包含未開放的 `/readyz`、`/docs` 或缺少的靜態檔）一律回 404 頁面（不回退到 SPA 首頁）。未知的 `/api/` 路徑（無論經 `web` 轉發或直接連 `api`）以及直接連 `api` 的其他未知路徑，則回統一 JSON 格式的 404 `not_found`。

上傳的大小上限與期限、連線數上限，以及 PostgreSQL 的語句與鎖等待期限，設定於 [apps/api/config/service.toml](../apps/api/config/service.toml)。

### 錯誤格式

```json
{"error": {"code": "pipeline_busy", "message": "另一個批次或管線作業正在執行中，請稍後再試"}}
```

下表列出 `api.errors.ERROR_CATALOG` 的全部 31 個錯誤代碼，以及僅由 `web`（nginx）反向代理層產生的 4 個代碼（標示「僅 nginx」）。`host_not_allowed`、`payload_too_large`、`internal_error` 在請求尚未送到 `api` 時也可能由 nginx 以相同 JSON 格式直接回應。

| HTTP 狀態 | `code` | 來源／說明 |
|---|---|---|
| 400 | `host_not_allowed` | Host 不在允許清單（見[網路開放範圍](installation-and-operations.md#網路開放範圍)）；`api` 與 nginx 都會檢查。WebSocket 交握若 Host 不在允許清單，由 `HostGuardMiddleware` 直接以 close code `1008` 關閉連線（無 JSON 本文） |
| 400 | `upload_incomplete` | 上傳途中連線中斷，批次未匯入（通常只在不經 `web`、直接連 `api` 時發生，呼叫端多半收不到此回應） |
| 400 | `bad_request` | 僅 nginx：解析 Host 前的請求格式錯誤，或標頭過大（nginx 內部 494 轉為 400） |
| 403 | `permission_denied` | 權限不足，或 `X-Actor-Role` 標頭缺漏／非法（工作流、AIS 模式切換與統一稽核查詢） |
| 404 | `not_found` | 找不到指定的路徑或資源 |
| 404 | `batch_not_found` | 找不到指定的批次 |
| 404 | `vessel_not_found` | 找不到此船舶的定位資料 |
| 404 | `event_not_found` | 找不到指定的事件 |
| 404 | `disposition_not_found` | 找不到指定的處置紀錄，或該紀錄不屬於指定的事件 |
| 404 | `track_not_found` | 找不到指定的航跡 |
| 404 | `association_not_found` | 找不到指定的身分關聯建議 |
| 404 | `lineage_event_not_found` | 找不到指定的系譜事件 |
| 404 | `workflow_not_found` | 找不到指定的工作流案件、計畫或任務 |
| 405 | `method_not_allowed` | 此路徑不支援所用的 HTTP 方法 |
| 408 | `upload_timeout` | 上傳逾時，請重新上傳 |
| 409 | `pipeline_busy` | 另一個批次或管線作業正在執行中 |
| 409 | `stage_prerequisite` | 管線階段前置條件尚未滿足、結果已過期，或相關資料須先重跑 |
| 409 | `event_status_conflict` | 事件狀態已被更新，請重新整理後再處置 |
| 409 | `event_not_current` | 此事件已不是現行事件，無法處置 |
| 409 | `ontology_conflict` | 本體層操作與現行狀態衝突（例如重複裁決、無效合併／拆分或重複還原） |
| 409 | `invalid_track_transition` | 不允許的航跡狀態轉移 |
| 409 | `workflow_conflict` | 工作流狀態或決策已被更新，請重新整理後再試 |
| 409 | `invalid_workflow_transition` | 不允許的工作流狀態轉移 |
| 413 | `payload_too_large` | 上傳內容超過大小上限；`api` 與 nginx 都會檢查 |
| 414 | `uri_too_long` | 僅 nginx：請求網址過長 |
| 415 | `unsupported_media_type` | `Content-Type` 必須是 `application/x-ndjson` |
| 422 | `invalid_request` | 請求參數或欄位不符規定（含未定義的欄位） |
| 422 | `invalid_batch` | 批次檔格式不符規定或沒有任何訊息 |
| 500 | `pipeline_failed` | 管線執行失敗，詳情請查看管線執行紀錄 |
| 500 | `ground_truth_invalid` | 對帳檔無法使用 |
| 500 | `internal_error` | 伺服器發生未預期的錯誤；`api` 與 nginx 都會使用 |
| 502 | `upstream_unavailable` | 僅 nginx：後端服務暫時無法連線 |
| 503 | `database_unavailable` | 目前無法連線資料庫或資料庫忙碌中，請稍後再試 |
| 504 | `upstream_timeout` | 僅 nginx：後端處理逾時（訊息：「後端處理逾時，操作可能仍在執行；重送前請先確認結果。」） |
| 其他 HTTP 錯誤 | `http_error` | 框架例外的備援代碼，狀態碼沿用原例外 |

`GET /api/evaluation/report` 在下列情況回 409 `stage_prerequisite`：該批次的管線階段尚未全部成功或已過期；持有該批次部分內容的其他批次有同樣情形；持有非 `online` 心跳的批次缺少現行站台關聯（見[升級既有資料庫](installation-and-operations.md#升級既有資料庫)）；或本批次內容中由某批次持有的 RF 偵測缺少現行關聯，或仍關聯到已被移出（例如重跑後移入隔離區）的 AIS 定位（須對該持有批次依序執行 `enrich_correlate` 與 `serve`）。503 `database_unavailable` 除了無法連線資料庫，也可能是資料庫忙碌：SQLite 鎖等待逾時，或 PostgreSQL 的鎖等待、語句逾時，稍後重送即可（重複上傳不新增資料，重跑不產生重複的事件與資料；[推論紀錄](limitations-and-ci.md#管線與執行)與 `pipeline_runs` 是執行紀錄，會逐次新增）。管線各階段分別提交，`POST /api/pipeline/run` 回 503 時較早的階段可能已經寫入。

同一時間只允許一個管線執行，匯入也算在內；此時另外送出的匯入與管線執行請求會收到 409 `pipeline_busy`，稍後重送即可，查詢類請求不會因此被拒。另一個批次仍在上傳或匯入中時，新的匯入請求同樣回 409 `pipeline_busy`。使用 SQLite 時這個鎖的範圍另有限制（見[已知限制](limitations-and-ci.md#管線與執行)）。管線在請求內同步執行，回應時即已完成。

## 處置與稽核

### 事件人工處置

- 事件初始狀態為待確認（`pending`），可處置為已確認（`confirmed`）、誤報（`false_positive`）或持續觀察（`monitoring`）；新狀態不可與目前狀態相同。
- 請求須附上操作員看到的 `expected_status`；若事件狀態已變更（可能是他人處置，或自己先前結果不明的送出其實已寫入），回 409 且不寫入。
- 已失效（非現行）的事件不可處置。
- 每次處置與狀態變更在同一交易寫入稽核表，稽核紀錄只能新增，不可修改或刪除。備註上限 1000 字。
- 管線重跑後，事件狀態與稽核紀錄保留。
- 每筆處置在同一交易保存寫入當下的事件證據快照（事件欄位、判定依據、全部關聯紀錄、相關紀錄的時間與座標、軌跡片段）。事件明細將快照與現行證據比對，回傳 `evidence_changed`；工作台顯示「處置後證據已變更」或「證據未變更」，並可展開快照。
- 加入快照功能之前寫入的處置沒有快照（`evidence_json` 與 `evidence_changed` 為 `null`），也不事後回填。快照格式版本無法辨識時，`evidence_changed` 同樣為 `null`。
- 從開啟明細到送出處置之間的管線重跑不會被偵測，見[已知限制](limitations-and-ci.md#管線與執行)。
- 送出處置後若收到 502、504、500 `internal_error`、無法解讀的回應或連線中斷，**結果不明**：處置可能已經寫入。工作台會重新載入，並在處置表單顯示訊息（沒有表單可接收時，例如已切換事件或頁面，改以通知顯示）；請先查看稽核軌跡，再決定是否重送。

### Append-Only 稽核資料表（6 張）

資料庫層透過 trigger（PostgreSQL 為單一 `*_append_only` trigger；SQLite 為 `*_no_update` 與 `*_no_delete` 雙 trigger）保護以下 6 張資料表僅允許 `INSERT`、禁止 `UPDATE` 與 `DELETE`：

| 資料表 | 用途 | 查詢端點 |
|---|---|---|
| `raw_messages` | 原始匯入訊息落地紀錄 | 管線內部／間接經事件與偵測查詢 |
| `event_dispositions` | 事件人工處置與證據快照紀錄 | `GET /api/events/{event_id}`、`GET /api/events/{event_id}/dispositions/{disposition_id}`、`GET /api/audit/events` |
| `track_lineage_events` | 航跡狀態變更、合併、拆分與還原之系譜紀錄 | `GET /api/ontology/tracks/{track_id}`、`GET /api/audit/events` |
| `fusion_inference_records` | 融合風險評分推論與解釋紀錄 | `GET /api/fusion/inferences`、`GET /api/audit/events` |
| `workflow_audit_log` | 決策工作流操作與 `permission_denied` 紀錄 | `GET /api/workflow/audit`、`GET /api/audit/events` |
| `ais_mode_audit_log` | AIS 資料模式切換與 `permission_denied` 紀錄 | `GET /api/ais-sources/audit`（`mode_audit` 欄位，提供未遮罩之路由切換與模式切換明細）、`GET /api/audit/events`（依 `X-Actor-Role` 遮罩） |

### 統一稽核查詢與 RBAC 遮罩（`GET /api/audit/events`）

實作見 [apps/api/replay/audit_masking.py](../apps/api/replay/audit_masking.py)：

- **`table_filter` 範圍**：支援 `all`（預設）、`workflow_audit_log`、`event_dispositions`、`track_lineage_events`、`fusion_inference_records`、`ais_mode_audit_log` 五張表（`GET /api/ais-sources/audit` 保留向後相容，提供未遮罩之路由切換與模式切換明細；`raw_messages` 為原始遙測原文表，不屬於稽核事件表）。
- **角色解析**：缺漏或空白 `X-Actor-Role` 一律 fail-closed 退回最嚴格的 `viewer`；非法角色標頭回 403 `permission_denied`。
- **四層遮罩規則**：

| `X-Actor-Role` | `masking_level` | `actor` 欄位 | `note_or_reason` 欄位 |
|---|---|---|---|
| `viewer`（含缺省） | `strict` | 僅保留首尾字元（如 `a***n`） | 固定取代為 `[已依權限遮罩]` |
| `operator` | `partial` | 僅保留首尾字元（如 `a***n`） | 超過 60 字元截斷並附加 `[內容已摘要遮罩]` |
| `approver` | `operational` | 原樣顯示 | 原樣顯示 |
| `admin` | `full` | 原樣顯示 | 原樣顯示 |

## 指標定義（API）

- **感測站健康**：取每站最新的心跳。逾時指該心跳比所有站點中最新的心跳早超過 300 秒（以資料時間為基準，不看系統時鐘；門檻為經驗值，見 [apps/api/config/service.toml](../apps/api/config/service.toml)）。
  - `offline`：回報 `offline` 或已逾時。
  - `degraded`：未逾時且回報 `degraded`。
  - `healthy`：其餘情況。
- **資料品質分數**：`valid ÷（valid + quarantined）`，以資料庫中所有批次的相異訊息計算，重複上傳不影響分數；沒有任何訊息時為 `null`。規格未定義此分數，此為本專案的約定。
- **事件趨勢**：以最新資料時間所在的小時為最後一桶，往前共 24 個小時桶。
- **模型推論統計**（`GET /api/models`）：每組（模型名稱、版本、特徵版本）一列，使用中的模型排第一，尚無推論紀錄也會列出。
  - `inference_count`：推論紀錄總筆數，重跑 `serve` 會增加。
  - `detection_count`：有推論紀錄的相異偵測數。
  - `label_counts`：各類別的偵測數，每筆偵測只計最新一次推論，加總等於 `detection_count`。
  - 平均與最長耗時、最早與最後推論時間涵蓋每一次推論。
