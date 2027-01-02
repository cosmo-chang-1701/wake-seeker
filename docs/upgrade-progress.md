# 升級進度紀錄

本文件追蹤民用海事態勢感知平台的階段性升級基線與檢查點狀態。所有驗證皆在隔離容器與零外部網路條件下執行，資料採合成或去識別化測試夾具。

## 檢查點總覽

| 檢查點 | 項目 | 狀態 | 備註 |
| --- | --- | --- | --- |
| C0 | 既有系統唯讀基線盤點 | 完成 | 已於 Docker 容器完成後端與評估基線驗證 |
| C1 | AIS 資料來源介面、`SyntheticAdapter`、時效與冷凍快照閘門（A-1） | 完成 | 通過 Gate 與 Reviewer 三項微調修訂 |
| C2 | 全球覆蓋網格、具名海域與 AIS 來源路由器（A-2） | 完成 | 已套用 4 項 Reviewer 微調，Docker `--network none` 33 passed、`mypy --strict` 通過 |
| C3 | 真實來源轉接器（Digitraffic／Open Waters／BarentsWatch） | 完成 | 已完成 Reviewer 首輪 6 項加固修訂；Docker `--network none` 49 passed、`mypy --strict` 通過 |
| C4 | 管線整合與介面串接 | 完成（後續變更見文末） | Stage 1 後端（`104 passed, 44 skipped`）；Stage 2 前端契約同步、`AisSourcesSection`、覆蓋網格 SVG 與測試（全專案 `tsc --noEmit` 與 `vitest` 通過）；原 `AIS_MODE`／4 唯讀端點／`docker-compose.live.yml` 分離設定已由文末「後續變更」取代 |
| C5 | M5 本體層、航跡狀態機與可逆系譜稽核 | 完成（導覽頁後續擴充） | Stage 1 後端（雙重方言 migration、`0010` + `0011`、12 個 `/api/ontology/*` 端點）；Stage 2 嚴格 OpenAPI 型別同步、`ellipse.ts`、`TrackWorkbenchSection`、`TracksPage`（`#/tracks`）與完整測試通過（導覽頁後續於 C7 Stage 2 擴充為 7 頁） |
| C6 | M6 融合特徵、預測、異常偵測、風險評分與基準評估 | 完成（專屬頁面為後續可選） | 純 Python 3.12 標準函式庫、雙重方言 migration（`0012` + `0013` append-only）、5 個 `/api/fusion/*` 嚴格 OpenAPI 端點、無 RF 降級契約與防洩漏評估通過（Docker `--network none` `35 passed, 21 skipped`、`generateApiTypes` OK）；API 契約已於 C7 Stage 2 同步前端，專屬視覺化頁面列為後續可選 |
| C7 | M7 輕量 RBAC、決策工作流狀態機與民用行動方案（COA） | 完成 | Stage 1 後端（雙重方言 migration、`0014` + `0015` append-only、Round-2 `67 passed` SQLite+Postgres／`38 passed, 29 skipped` 離線）；Stage 2 嚴格 OpenAPI 型別同步（含 C6 5 端點 + C7 11 端點）、RBAC 切換器、三視圖同步連動 `WorkflowWorkbenchSection`、`WorkflowPage`（`#/workflow`）與測試通過 |
| C8 | M8 情境重播、分層評估、A/B 比較、WebSocket、RBAC 遮罩、備份腳本與文件收斂 | 完成（C0–C8 全部完成；部分紀錄由後續變更更新） | Stage 1 後端（Docker `--network none` `70 passed, 45 skipped`、`mypy --strict` 0 errors）；Stage 2 契約同步、`wsClient.ts` + 測試、SVG 座標半球標籤修正、`README.md` 民用定位與已知限制（Docker `--network none` `generate-api-types --check` OK、`tsc --noEmit` OK、Vitest **`24 passed (524 tests)`**，後續變更後為 `528 tests`；全庫安全掃描 `TOTAL_SCAN_HITS=0`） |

## C0 既有基線驗證結果

- **SQLite pytest（Docker）**：`1064 passed, 559 skipped`。
- **評估管線（`eval.run`）**：通過。
- **釘選版本檢查（`check-pinned-versions.sh`）**：通過。
- **前端檢查**：因宿主環境 `node_modules` 不完整，於基線盤點階段略過。

## C1（A-1）實作摘要

- **新增介面與模型（`apps/api/ais_sources/models.py`）**：
  - `BBox`、`AreaQuery`（支援 bbox 與 center/radius 近似外接框，含極區與跨國際換日線考量）、`AisRecord`、`AisBatchMetadata`、`AisBatch`、`SourceAdapter` 協定與 `ensure_utc`。
- **新增時效與冷凍快照閘門（`apps/api/ais_sources/staleness.py`）**：
  - 僅以 `position_at` 計算定位年齡，避免剛取回的舊快取因 `received_at` 較新而誤判為即時。
  - 預設閾值（可調經驗值）：`live_max_age_s = 900.0`、`stale_max_age_s = 3600.0`、`frozen_median_age_s = 3600.0`。
  - 當整批中位數年齡超過 `frozen_median_age_s` 時標記為 `frozen_snapshot`，`filter_situational_records` 阻擋整批資料。
- **新增合成轉接器（`apps/api/ais_sources/synthetic.py`）**：
  - 封裝既有 `simulator.scenario.build_scenario`（不修改模擬器，亦不於 `apps/api/pipeline/` 匯入 `simulator`）。
  - 明確標示 `source = "synthetic"` 並於 `attribution` 聲明為合成資料；遇模擬器注入缺值訊息時安全略過。
  - 支援固定種子重現、區域線性對映（含跨換日線邊界框與端點貼齊防護）與 `anchor_to_now` 相對時間平移。
- **去識別化回歸夾具與測試**：
  - `apps/api/tests/fixtures/ais_sources/taiwan_strait_frozen_27h.json`：重現約 27 小時冷凍快照情境（`999*` 測試 MMSI、無真實船名或憑證）。
  - `apps/api/tests/test_ais_adapter_and_staleness.py`：純單元與夾具回歸測試，零外部網路呼叫。

## C1 Gate 驗證與 Reviewer 修訂紀錄

- **`check_scope.sh`**：`7 changed file(s), 0 violation(s)`。
- **Docker `--network none` pytest**：`21 passed in 5.27s`（`apps/api/tests/test_ais_adapter_and_staleness.py`）。
- **`mypy --strict`**：`Success: no issues found in 4 source files`。
- **安全掃描（本機路徑／機密／敏感詞）**：`0 hits`。
- **Reviewer 三項微調修訂（已完成）**：
  1. `_remap_coordinates` 於 `lat_frac` / `lon_frac` 端點直接貼齊目標邊界，並防護跨換日線內插經度避免非二進位浮點數 1 ULP 外溢。
  2. `_with_coordinates` 與 `_shift_time` 改用 `dataclasses.replace(...)` 取代逐欄複製。
  3. 補齊測試：`median_age_s == frozen_median_age_s`（`3600.0s`）為 `fresh`、`AreaQuery` 部分圓形參數驗證失敗、非二進位跨換日線浮點邊界框 `target.contains(...)` 全數通過、以及模擬器注入缺值 AIS 訊息確實被略過（比對 `build_scenario(42)`）。

## C2（A-2）實作摘要

- **全球網格與跨換日線拆分（`apps/api/ais_sources/grid.py`）**：
  - `GlobalGrid`（預設步長 `DEFAULT_GRID_STEP_DEG = 10.0`，共 `18×36 = 648` 格）、`GridCell`、`split_antimeridian_bbox`、`dedupe_records`。
  - 驗證步長須可整除 `180.0` 與 `360.0`；上界落於格線時不溢入鄰格；跨國際換日線查詢顯式拆分為兩段並依 `(mmsi, position_at)` 去重（保留 `received_at` 較新者，並以來源與測站穩定打破平手）。
- **具名海域目錄（`apps/api/ais_sources/regions.py`）**：
  - 定義 15 個預設民用海事關注區域（含 `taiwan_strait` = `BBox(21.0, 118.0, 26.0, 123.0)`），提供 `get_region` 與依 `region_id` 排序的 `list_regions`。
- **覆蓋聲明與備援優先鏈（`apps/api/ais_sources/coverage.py`）**：
  - `CoverageDeclaration`（支援全球或跨換日線邊界框，邊界格線不溢入鄰格）與 `CoverageRegistry`（拒絕重複註冊）。
  - `chain_for_cell` / `chain_for_bbox` / `resolve_area_chain` 的 `fallback_source` 預設為 `None`，不強制將合成來源混入真實模式優先鏈；公海未覆蓋區域回傳空鏈 `()`。
- **顯式合成總開關與健康度感知路由器（`apps/api/ais_sources/router.py`）**：
  - **嚴格模式隔離（`RouterConfig.use_synthetic: bool = False`）**：
    - `use_synthetic=True`（合成模式）：所有查詢僅使用 `synthetic_source`（`is_synthetic=True`、`unavailable_notice=None`、`candidate_chain=(synthetic_source,)`），絕不呼叫任何真實轉接器。
    - `use_synthetic=False`（真實模式）：所有查詢僅使用真實來源，絕不要求亦絕不呼叫或退回 `synthetic_source`；覆蓋表即使誤註冊 `synthetic_source` 亦會被排除。當區域未覆蓋或所有真實來源不可用／凍結／限流／不健康時，回傳空批次（`records=()`、`active_source=None`、`is_synthetic=False`）與以 `NO_LIVE_SOURCE_NOTICE = "無可用真實來源"` 開頭的 `unavailable_notice`（含各來源失敗原因或「無覆蓋的真實來源」）。
  - 健康閘門（`evaluate_source_health`）：涵蓋 HTTP `429`、非 2xx、空回應、冷凍快照、無即時紀錄與低即時比例等條件，並保留 `truncated` 狀態。
  - `N = 3` 遲滯恢復（可調經驗預設值 `recovery_successes_required=3`）：高優先來源須連續健康達標才切回，中間任一次失敗即歸零；若當前活躍真實來源突發失敗且無其他可用來源，則直接切換至已健康探測的候選來源。
  - HTTP `429` `Retry-After` 退避（缺省時採 `default_rate_limit_backoff_s=60.0` 可調預設值）。
  - 不可變切換稽核紀錄 `SwitchAuditEvent`（`new_source: str | None`），單次結果僅含當次事件，`audit_log()` 回傳累積歷史。
- **單元測試與驗證（`apps/api/tests/test_ais_grid_and_router.py`）**：
  - 涵蓋網格邊界／跨換日線／去重、15 個具名海域、覆蓋優先鏈與空鏈、合成開關 ON/OFF 隔離、重用 `taiwan_strait_frozen_27h.json` 冷凍快照切換、全數不可用與未覆蓋空回應、`N=3` 遲滯恢復與歸零、`429` 退避呼叫次數、跨換日線合併與最嚴重 HTTP 狀態保留。
  - **Docker `--network none` pytest（C1 + C2）**：`33 passed in 14.36s`。
  - **`mypy --strict`（`apps/api/ais_sources` 與 `test_ais_grid_and_router.py`）**：`Success: no issues found in 9 source files`。
  - **安全掃描（本機路徑／機密／敏感詞）**：`0 hits`。
- **Reviewer 四項微調修訂（已完成）**：
  1. 移除 `test_ais_grid_and_router.py` 中兩處未使用的 `# type: ignore[arg-type]` 註解。
  2. 將測試中承接健康批次指標的區域變數 `rate_limited` 更名為 `fresh_metrics`。
  3. `router.py` 真實模式防禦性排除所有於 `CoverageRegistry` 宣告為 `coverage_type == "synthetic"` 的異名來源，並於測試補上 `alt_synthetic` 排除與零呼叫斷言。
  4. 於 `test_router_hysteresis_recovery_and_streak_reset` 補上累積 `router.audit_log()` 完整事件序列斷言。

## C3（A-3）實作摘要

- **官方 API 契約查證紀錄**：
  - **Digitraffic（Fintraffic，CC BY 4.0，免金鑰）**：`/api/ais/v1/locations` 無 `bbox` 參數，回傳 GeoJSON `FeatureCollection`（`coordinates=[lon, lat]`、`timestampExternal` 為 Unix epoch 毫秒），需帶 `Accept-Encoding: gzip` 與 `Digitraffic-User`；另呼 `/api/ais/v1/vessels` 依 `mmsi` 結合 `name` 與 `shipType`。
  - **Open Waters（`ais.openwaters.io`，經官方 OpenAPI `/openapi.json` 與單次探針查證）**：`GET /v1/vessels?bbox=minLat,minLon,maxLat,maxLon` 回傳 GeoJSON `FeatureCollection`（含 `attribution` 字典與可選 `truncated`）；特徵僅採 `position_at` 計算時效（絕不使用 `seen`），缺漏 `sog`/`cog` 保留 `None` 不偽造 `0.0`，並原樣保留回應 `attribution` 字典聲明。
  - **BarentsWatch（Kystverket，NLOD，OAuth2 `client_credentials`）**：透過 `POST https://id.barentswatch.no/connect/token`（`scope=ais`）取得 bearer token 並快取至到期前 `60s`；以 `POST /v1/latest/combined?modelType=Simple&modelFormat=Json` 傳送閉合 GeoJSON Polygon `geometry`（`[lon, lat]`），解析 `mmsi`、`msgtime`、`latitude`、`longitude`、`speedOverGround`、`courseOverGround`、`shipType`、`name`。
- **模型與共用傳輸層（`apps/api/ais_sources/models.py`、`http_client.py`）**：
  - 放寬 `AisRecord.sog`、`AisRecord.cog` 為 `float | None`（仍拒絕 `bool` 與非有限浮點數），維持 C1／C2 相容。
  - 新增 `HttpRequest`、`HttpResponse`（含不分大小寫標頭查詢與整數／HTTP-date `Retry-After` 解析）、`HttpTransport` 協定、`UrllibHttpTransport`（支援 gzip 解壓與 `HTTPError` 回傳），以及嚴格型別時間／數值／GeoJSON 解析輔助函式。
- **三個真實轉接器與來源目錄**：
  - `apps/api/ais_sources/digitraffic.py`（`DigitrafficAdapter`）：客戶端 bbox 過濾、`/vessels` join（`429` 立即失敗、非 `429` 異常僅降級中繼欄位）。
  - `apps/api/ais_sources/open_waters.py`（`OpenWatersAdapter`）：具名 `User-Agent`、預設 `min_poll_interval_s = 60.0` 節流與 `429` 退避（不呼叫傳輸層）、跨國際換日線分段合併去重與 `truncated` 聯集。
  - `apps/api/ais_sources/barentswatch.py`（`BarentsWatchAdapter`）：僅自 `BARENTSWATCH_CLIENT_ID`／`BARENTSWATCH_CLIENT_SECRET` 讀取憑證，缺省時回傳空批次與 `http_status=503` 供路由器略過且不外洩機密、`401` 主動清快取、跨國際換日線分段查詢。
  - `apps/api/ais_sources/catalog.py`（`SOURCE_CATALOG`、`build_default_registry`）：註冊已實作的 `digitraffic`、`barentswatch`、`open_waters`（不含 `synthetic`），並為 `aishub`、`global_fishing_watch`、`satellite_ais` 保留僅文件佔位（`implemented=False`、`declaration=None`）。
- **去識別化夾具與零網路測試**：
  - 新增 `apps/api/tests/fixtures/ais_sources/` 下 4 份去識別化夾具（`999*` 測試 MMSI、合成船名或 `null`，無任何真實憑證）：`digitraffic_locations.json`、`digitraffic_vessels.json`、`open_waters_geojson.json`、`barentswatch_combined.json`。
  - 新增 `apps/api/tests/test_ais_real_adapters.py`：涵蓋標頭、客戶端過濾、MMSI join、gzip 解壓、`Retry-After`、節流與 `429` 退避、`position_at` 嚴格時效、OAuth2 快取與刷新、憑證缺失安全略過、來源目錄排除佔位與 `synthetic`、以及路由器整合煙霧測試。
- **驗證結果**：
  - **Docker `--network none` pytest（C1 + C2 + C3）**：`49 passed in 10.38s`。
  - **`mypy --strict`（`apps/api/ais_sources`）**：`Success: no issues found in 13 source files`。
  - **安全掃描（本機路徑／機密／敏感詞）**：`0 hits`。
- **Reviewer 首輪修訂紀錄（已完成 6 項加固）**：
  1. `http_client.py` 改以 `gzip.GzipFile` 串流分塊有上限解壓（`MAX_DECOMPRESSED_BYTES = 64 MiB`，可於 `UrllibHttpTransport.__init__` 設定）、`Content-Encoding` 改嚴格比對逗號分隔詞元 `{"gzip", "x-gzip"}`，並將 `parse_retry_after_sec` 上限箝制於 `MAX_RETRY_AFTER_SEC = 86_400`。
  2. `http_client.py` 的 `except urllib.error.HTTPError as exc:` 改以 `with exc:` 確保關閉底層回應串流，並攔截 `(gzip.BadGzipFile, EOFError, OSError, ValueError)`（超限回傳 `b""`、畸形保留原始位元組）以完整保留 `429`/`5xx` 狀態碼與 `Retry-After`。
  3. `http_client.py` 驗證 URL scheme 僅允許 `http`／`https`，拒絕 `file://` 等非預期協定。
  4. `digitraffic.py` 支援頂層 `feature["mmsi"]` 作為 `properties["mmsi"]` 缺省時的後備欄位。
  5. `open_waters.py` 以 `MAX_RETRY_AFTER_SEC` 箝制 `429` 退避秒數；`barentswatch.py` 以 `MAX_TOKEN_TTL_S = 86_400.0` 箝制 `expires_in`，防止 `timedelta` 溢位。
  6. `test_ais_real_adapters.py` 補齊壓縮上限拒絕、畸形 gzip 錯誤回應與串流關閉、非 `http(s)` scheme 拒絕、Digitraffic `/vessels` `429` 與頂層 `mmsi` 後備、BarentsWatch `401` 清快取重換權杖與跨換日線 Polygon 拆分，以及極端 `Retry-After`／`expires_in` 箝制測試。

## C4 Stage 1（A-4 Backend）實作摘要

- **跨國際換日線重複拆分修正**：於 `OpenWatersAdapter` 與 `BarentsWatchAdapter` 宣告 `handles_antimeridian = True`（並為 `BarentsWatchAdapter.from_env` 支援可選 `env` 參數），`AisSourceRouter._fetch_adapter_batch` 改為直接呼叫 `adapter.fetch(...)` 一次，消除 `OpenWatersAdapter` 60 秒節流防護自我觸發 `429` 問題。
- **多來源合併去重（`apps/api/ais_sources/merge.py`）**：實作 `merge_batches(batches, registry)`，依 `(mmsi, position_at)` 去重，平手依 `received_at` 較新 > `COVERAGE_PRIORITY[coverage_type]` > `(source, station)` 穩定決勝；聯集 `truncated`、依 `http_status_severity` 取最嚴重狀態碼、取最大 `retry_after_sec` 並保留所有來源歸屬聲明。
- **管線橋接（`apps/api/ais_sources/bridge.py`）**：實作 `BridgeResult` 與 `ais_batch_to_raw_batch`，嚴格維持 `raw_messages.source = "ais"` 列舉契約，保留 `ais_source`／`station`／`position_at`／`age_s`／`staleness_level`／`vessel_name` 來源欄位；缺失 `sog`/`cog` 保留 `None`（由 `dedupe_validate` 誠實隔離為 `missing_value`）；冷凍快照整批阻擋並標記 `frozen_snapshot=True`。
- **執行期設定與嚴格開關（`apps/api/ais_sources/runtime.py`）**：支援 `AIS_MODE`（預設 `synthetic`）、`AIS_REGION`（預設 `taiwan_strait`）、`AIS_MERGE_MODE`（預設 `false`）、`DIGITRAFFIC_USER`、`OPEN_WATERS_USER_AGENT`、`AIS_GRID_STEP_DEG`，嚴格驗證無效輸入；提供 `build_runtime_router`、`build_runtime_context`、`build_status_snapshot`、`build_coverage_cells` 與 `get_runtime_context`。（**註**：`AIS_MODE` 環境變數已移除，改由前端即時切換按鈕與資料庫持久化控制，見文末「後續變更」章節。）
- **唯讀 API 與 OpenAPI**：新增 `apps/api/schemas/ais_sources.py` 與 `apps/api/routes/ais_sources.py`，暴露 `/api/ais-sources/status`、`/api/ais-sources/coverage`、`/api/ais-sources/regions`、`/api/ais-sources/audit`（啟動與 GET 皆零外部網路呼叫），註冊於 `apps/api/main.py`、同步 `apps/api/tests/test_openapi.py` 並重新產生 `apps/api/openapi.json`。（**註**：原 4 個唯讀端點紀錄已由後續變更擴充，另新增 `POST /api/ais-sources/mode`，見文末「後續變更」章節。）
- **品質報告優雅降級（`apps/api/pipeline/quality.py`、`apps/api/schemas/quality.py`）**：向後相容新增 `data_mode`、`rf_available`、`unavailable_event_types`、`stale_count`、`expired_count`（並依 `data_mode` 動態設定 `synthetic`）；真實 AIS-only 批次不反向匯入 `simulator`，也不偽造 RF 資料。
- **離線預設與選用連線覆寫**：維持 `docker-compose.yml` 完全離線不變，新增不含未釘選 `image:` 的 `docker-compose.live.yml`（提供 `egress` 網路與 AIS 環境變數），並於 `.env.example` 補充佔位設定與升級路徑說明。（**註**：`docker-compose.yml` 離線預設與 `docker-compose.live.yml` `egress` 設定已由後續變更取代——`egress` 網路與選用非模式 AIS 設定已併入預設 `docker-compose.yml`，`docker-compose.live.yml` 僅作向後相容保留，見文末「後續變更」章節。）
- **A 階段總驗收與驗證結果（`apps/api/tests/test_ais_pipeline_integration.py`）**：
  - **Docker `--network none` pytest（DoD 全組 8 檔）**：`104 passed, 44 skipped in 14.23s`（skipped 為需 PostgreSQL 之測試案例）。
  - **`bash .github/scripts/check-pinned-versions.sh`**：`版本固定檢查通過`。
  - **公開倉庫安全掃描（本機路徑／機密／敏感詞）**：`0 hits`。
  - **`mypy --strict`**：`wake-seeker-api:latest` 容器映像未內建 `mypy` 執行檔，此項未於容器內執行（已於前階段紀錄型別檢查基線）。

## C4 Stage 2（A-4 Frontend）實作摘要

- **OpenAPI 型別與 API 契約同步**：
  - 於 Docker（`node:24.24.0-alpine3.25`、`--network none`）重新產生 `apps/web/src/api/schema.generated.ts`。
  - 於 `apps/web/src/api/types.ts` 新增 `AisMode`、`AisCoverageType`、`AisSourceCatalogItem`、`AisSourcesStatusResponse`、`CoverageCellItem`、`AisCoverageResponse`、`RegionItem`、`AisRegionsResponse`、`SwitchAuditItem`、`AisAuditResponse`，並將 `QualityReport` 同步擴充為包含 `data_mode`、`rf_available`、`unavailable_event_types`、`stale_count`、`expired_count`。
  - 於 `apps/web/src/api/client.ts` 新增 `fetchAisSourcesStatus`、`fetchAisCoverage`、`fetchAisRegions`、`fetchAisAudit`（僅呼叫後端 `/api/ais-sources/*`，絕無前端外部 AIS 請求）。
  - 於 `apps/web/src/api/contract.ts` 登錄 4 個新端點，維持 `allOperationsCovered` 與 `StrictEquals` 編譯期對齊。
- **系統狀態頁面 AIS 來源與覆蓋區塊（`apps/web/src/components/system/AisSourcesSection.tsx`、`apps/web/src/pages/SystemPage.tsx`）**：
  - 獨立透過 `useApiData` 載入 `/api/ais-sources/{status,coverage,audit}` 並重用既有 `SourceStatus` 元件與 Tailwind 設計代幣。
  - 明確區分「合成資料（不代表真實船舶）」與「真實模式（無 ground truth 對帳）」徽章；顯示關注海域、合併模式／單一來源、RF 可用狀態；當 `!rf_available` 時列出 `unavailable_event_types`（含中文標籤與代號），並以 `role="status"` 警示橫幅呈現 `unavailable_notice`。
  - 來源目錄表顯示覆蓋類型、狀態（`已啟用`／`未設定憑證`／`未實作（僅文件）`）、授權與限制說明；`digitraffic` 提供安全外部 `CC BY 4.0` 連結（`target="_blank" rel="noopener noreferrer"`）並註明已正規化；`open_waters` 與 `barentswatch` 以純 React 文字原樣保留歸屬聲明（未使用原始 HTML 注入）。
  - 全球 10°×10° 覆蓋網格 SVG（`36 × 18`、緯度北至南、經度 −180 至 180）僅對 `has_coverage === true` 的格位依 `best_source_type` 著色，無覆蓋格維持透明框線（`fill="transparent"`）並以圖例明確標示「無覆蓋格（未提供即時資料，不繪製為有資料）」。
  - 來源切換稽核表以 `formatTime` 顯示 UTC 時間，並處理空清單與 `null` 來源（顯示「無」）。
- **測試（`AisSourcesSection.test.tsx`、`SystemPage.test.tsx`）**：
  - 更新 `SystemPage.test.tsx` `stubApi` 回應 `/api/ais-sources/{status,coverage,audit}` 以維持既有 24 項測試全數通過。
  - 新增 `AisSourcesSection.test.tsx`（5 項），驗證合成／真實徽章、`unavailable_notice`、無 RF 事件類型、Digitraffic CC BY 4.0 外連、Open Waters／BarentsWatch 純文字原文（防 HTML 注入）、覆蓋／無覆蓋網格區分與稽核表空值／UTC 格式。
- **驗證結果（Docker `node:24.24.0-alpine3.25`、`--network none`）**：
  - `node apps/web/scripts/generate-api-types.mjs --check`：通過（exit 0）。
  - 更新 `apps/web/src/pages/PipelinePage.test.tsx` 內 `QualityReport` 測試夾具，補齊 5 個新增必填欄位（`data_mode`、`rf_available`、`unavailable_event_types`、`stale_count`、`expired_count`）。
  - `tsc --noEmit`（唯讀掛載既有 `apps/web/node_modules`）：**通過（exit 0，零錯誤）**，含 `contract.ts` `ApiContractChecks` 與所有前端檔案。
  - `vitest run`（唯讀掛載既有 `apps/web/node_modules` + `nginx.conf` + `--tmpfs .vite-temp`）：
    - 前批 5 檔通過（`136 tests`）：`client.test.ts`（23）、`generate-api-types.test.mjs`（30）、`AisSourcesSection.test.tsx`（5）、`render-nginx-conf.test.mjs`（54）、`SystemPage.test.tsx`（24）。
    - 補齊 `PipelinePage.test.tsx` 後複驗 3 檔通過（`72 tests`）：`AisSourcesSection.test.tsx`（5）、`SystemPage.test.tsx`（24）、`PipelinePage.test.tsx`（43）。
- **Reviewer 6 項微調修訂（已完成）**：
  1. `apps/api/ais_sources/runtime.py`：`AisRuntimeContext.configured_sources` 型別改為 `Mapping[str, bool]`，並以 `MappingProxyType(...)` 封裝，避免快取單例遭原地修改。
  2. `apps/api/ais_sources/runtime.py`、`apps/api/routes/ais_sources.py`：`build_coverage_cells(...)` 新增可選參數 `grid: GlobalGrid | None = None`，由 `ais_sources_coverage` 傳入 `grid=context.grid` 重用快取網格。
  3. `apps/api/ais_sources/bridge.py`：移除重複呼叫 `evaluate_batch_staleness` 的 `filter_situational_records`，於 `not include_expired` 時直接依 `report.record_statuses` 過濾（`report.is_frozen_snapshot` 仍整批阻擋）。
  4. `apps/web/src/components/system/AisSourcesSection.tsx`：`unavailable_notice` 警示橫幅改以 `status.unavailable_notice !== null && status.unavailable_notice.trim() !== ""` 保護。
  5. `apps/web/src/components/system/AisSourcesSection.tsx`：覆蓋網格依 `(row, col)`（北至南、西至東）排序，並先繪製無覆蓋格再繪製有覆蓋格，確保無覆蓋框線不蓋住有覆蓋邊界。
  6. `apps/web/src/components/system/AisSourcesSection.test.tsx`、`apps/web/src/pages/SystemPage.test.tsx`：補齊覆蓋網格 SVG `viewBox`（`0 0 504 252`）、繪製順序與格位 `x`/`y` 座標斷言；並於 `SystemPage.test.tsx` 的錯誤隔離 `it.each` 表格新增 `aisStatus`、`aisCoverage`、`aisAudit` 三項獨立失敗驗證。
- **修訂後複驗結果（Docker `--network none`）**：
  - 後端 pytest（6 檔：`test_ais_pipeline_integration.py`、`test_openapi.py`、`test_api_quality.py`、`test_ais_adapter_and_staleness.py`、`test_ais_grid_and_router.py`、`test_ais_real_adapters.py`）：`90 passed, 16 skipped in 12.11s`。
  - 前端 `generate-api-types.mjs --check`：`exit 0`；`tsc --noEmit`：`exit 0`；`vitest run`（3 檔：`AisSourcesSection.test.tsx` 5、`SystemPage.test.tsx` 27、`PipelinePage.test.tsx` 43）：**`3 passed (75 tests)`**。
  - `oxlint`：未執行（既有 `node_modules/.bin` 未安裝 `oxlint`，且工作樹未安裝 `node_modules`）。

## C5 Stage 1（M5 Backend）實作摘要

- **雙重方言 Migration 與不可變稽核表**：
  - `apps/api/migrations/0010_ontology_tracks.sql`：向後相容擴充 `vessels`（`imo`、`name`、`flag`、`length_m`、`beam_m`、`schema_version`）與 `events`（`track_id`），並新增 `emitters`、`ontology_stations`、`detections`、`tracks`、`track_lineage_events`、`track_associations`、`assets`、`tasks` 八張雙重方言共用表與查詢索引（SQLite + PostgreSQL）。
  - `apps/api/migrations/0011_track_lineage_append_only.{postgresql,sqlite}.sql`：為 `track_lineage_events` 設立不可變 trigger（阻擋 `UPDATE`／`DELETE`，PostgreSQL 另以敘述層級 trigger 阻擋 `TRUNCATE`）。
  - `apps/api/db_roles.py`：將 `track_lineage_events` 註冊為 `_APPEND` 並納入 `_PROTECTED_TABLES`，其餘七張新表（`emitters`、`ontology_stations`、`detections`、`tracks`、`track_associations`、`assets`、`tasks`）註冊為 `_UPSERT`。
- **本體層模組與航跡狀態機（`apps/api/ontology/`）**：
  - `models.py`：定義 `ALLOWED_TRACK_TRANSITIONS`（`tentative`／`confirmed`／`coasting`／`closed`，`closed` 為終態僅能透過 `revert` 還原）、`LineageEventKind`、`AssociationStatus`、`StationHealth`、`AssetType`、`AssetAvailability`、`TaskStatus` 與不確定性橢圓計算（`compute_uncertainty_ellipse`）。
  - `builder.py`、`repository.py`、`service.py`：提供批次本體同步（`sync_batch_ontology`）、航跡明細與時間軸查詢、狀態轉移、合併、拆分、可逆系譜復原（`revert_lineage_event`）與 AIS↔RF 關聯決策（`decide_association`）。
- **REST API（`apps/api/routes/ontology.py`，共 12 個 `/api/ontology/*` 端點）**：
  - `POST /api/ontology/sync`
  - `GET /api/ontology/tracks`、`GET /api/ontology/tracks/{track_id}`、`GET /api/ontology/tracks/{track_id}/timeline`
  - `POST /api/ontology/tracks/merge`、`POST /api/ontology/tracks/{track_id}/status`、`POST /api/ontology/tracks/{track_id}/split`
  - `POST /api/ontology/lineage/{lineage_id}/revert`
  - `GET /api/ontology/associations`、`POST /api/ontology/associations/{association_id}/decision`
  - `GET /api/ontology/emitters`、`GET /api/ontology/assets`

## C5 Stage 2（M5 Frontend）實作摘要

- **嚴格 OpenAPI 契約修復與型別產生器同步**：
  - 於 `apps/web/scripts/generate-api-types.mjs` 僅擴充 `METADATA_KEYWORDS`（新增 `minLength`、`minItems`、`maxItems`），完整保留對 `additionalProperties: true` 的嚴格拒絕防護。
  - 於 `apps/api/schemas/ontology.py` 將 4 處未定型 `dict[str, object]` 替換為嚴格 Pydantic 模型（`AssociationEvidenceResponse`、`LineageSnapshotResponse`、`TimelineEntryDetailsResponse`，並以 `@field_validator` 相容轉換原始快照字典且不修改路由），重新產生 `apps/api/openapi.json` 與 `apps/web/src/api/schema.generated.ts`。
  - 於 `apps/api/tests/test_ontology_tracks.py` 補齊結構化欄位往返斷言。
- **前端 API 客戶端與契約驗證（`apps/web/src/api/{types,client,contract}.ts`）**：
  - 補齊 12 個 `/api/ontology/*` 端點的嚴格 TypeScript 型別（零 `any`）、客戶端函式（`syncOntology`、`fetchOntologyTracks`、`fetchOntologyTrackDetail`、`fetchOntologyTrackTimeline`、`transitionOntologyTrackStatus`、`mergeOntologyTracks`、`splitOntologyTrack`、`revertOntologyLineage`、`fetchOntologyAssociations`、`decideOntologyAssociation`、`fetchOntologyEmitters`、`fetchOntologyAssets`），並全數登錄於 `contract.ts` `ClientOperationContracts`。
- **不確定橢圓幾何與航跡本體工作台（`ellipse.ts`、`TrackWorkbenchSection.tsx`、`TracksPage.tsx`）**：
  - 新增純函式 `ellipseSvgPoints` 與 `ellipseGeoPoints`（正北為 0° 順時針方位角，供 SVG 預覽與未來 Leaflet 複用）。
  - 新增 `TrackWorkbenchSection` 與 `TracksPage` 掛載於 `#/tracks`（`航跡本體`），並同步更新 `App.tsx` 與 `App.test.tsx`（6 個導覽頁，不更動既有 M1–M4 頁面；**註**：後續已於 C7 Stage 2 擴充為 7 個導覽頁，新增 `#/workflow`）。
  - 航跡清單與證據時間軸明確呈現 A 階段來源欄位（`source`、`station`、`position_at`、`age_s`），明細區顯示 SVG 不確定橢圓與不可變 `original_track_id` 徽章；所有狀態轉移、合併、拆分、復原與 AIS↔RF 關聯決策皆強制填入 `actor` 與 `reason`，並以 `role="alert"` 原樣呈現 `409 ontology_conflict` 等後端錯誤。
- **驗證結果（Docker `--network none`）**：
  - 後端 pytest（`test_ontology_tracks.py`、`test_openapi.py`）：`32 passed, 11 skipped in 10.68s`。
  - 前端 `generate-api-types.mjs --check`、`tsc --noEmit` 與 `vitest run`（`generate-api-types.test.mjs` 30、`client.test.ts` 23、`App.test.tsx` 28、`TrackWorkbenchSection.test.tsx` 7）：共 `88 passed`（exit 0）。

## C6 Stage 1（M6 Backend）實作摘要

- **雙重方言 Migration 與不可變稽核表**：
  - `apps/api/migrations/0012_fusion_predictions.sql`：新增 `fusion_feature_records`、`fusion_inference_records`、`fusion_predictions`、`fusion_anomalies` 四表與查詢索引（SQLite + PostgreSQL 共用）。
  - `apps/api/migrations/0013_fusion_inference_append_only.{postgresql,sqlite}.sql`：為 `fusion_inference_records` 設立不可變 trigger（阻擋 UPDATE／DELETE，PostgreSQL 另阻擋 TRUNCATE）。
  - `apps/api/db_roles.py`：將 `fusion_inference_records` 註冊為 `_APPEND` 並納入 `_PROTECTED_TABLES`，其餘三表註冊為 `_UPSERT`。
- **純 Python 3.12 標準函式庫融合與評估核心（`apps/api/fusion/`，零新增第三方套件）**：
  - `features.py`：版本化特徵字典 `fusion-features-1`（涵蓋 `ais_behavior`、`rf_signal`、`station_health`、`spatiotemporal`、`freshness_provenance` 五大群組共 16 項特徵），明定 `AIS_ONLY_FEATURE_NAMES` 與 `RF_FEATURE_NAMES`；`rf_available=False` 時嚴格維持 RF 特徵為 `None`、`rf_missing=1.0`，並拒絕填入非空或合成 RF 值。
  - `dataset.py`：確定性合成資料集產生器（`99910*` 測試 MMSI、一律標記 `data_mode="synthetic"`），提供防洩漏 `split_by_vessel`、`split_by_time` 與 `assert_no_vessel_leakage`／`assert_no_time_leakage`。
  - `models.py`：純 Python 確定性 L2 正則化邏輯迴歸（僅使用訓練集標準化）與線性規則基線，於完全相同無洩漏測試集比較混淆矩陣、P/R/F1 與失敗案例；支援依 `fp_cost`／`fn_cost` 調整之 `cost_adjusted_threshold`。
  - `prediction.py`：重用 `api.pipeline.geo.dead_reckon` 執行短期大圓軌跡預測與隨時間成長之不確定橢圓；AIS 中斷外推（Coasting）提供純民用海事再獲取建議。
  - `anomalies.py`：確定性實作全部五類異常候選偵測（`ais_gap`、`abnormal_dwell`、`sudden_speed_drop`、`loitering`、`rendezvous`）。
  - `risk.py`：輸出可解釋風險分數、貢獻因子排序、信心度與確定性 `input_hash`；`data_mode="live"` 強制 `performance_claim_allowed=False` 並附加明確免責聲明。
  - `repository.py`：參數化 `?` 存取輔助，對 `fusion_inference_records` 僅執行純 INSERT。
- **嚴格 REST API 與 OpenAPI 契約**：
  - 新增 `apps/api/schemas/fusion.py`（具名 `FusionFeatureValues`，零 `additionalProperties: true`，改以 `@field_validator` 取代 `exclusiveMinimum`/`exclusiveMaximum` 以完全相容 `generate-api-types.mjs`）與 `apps/api/routes/fusion.py`（5 端點：`GET /api/fusion/feature-dictionary`、`POST /api/fusion/evaluate`、`POST /api/fusion/predict-track`、`POST /api/fusion/analyze-risk`、`GET /api/fusion/inferences`）。
  - 註冊於 `apps/api/main.py`，更新 `apps/api/tests/test_openapi.py` 並於 Docker 內重新匯出 `apps/api/openapi.json`。
- **基準評估指標（`seed=42`、`count=240`、`split_mode=by_vessel`、`train=174`、`test=66`、`fp_cost=1.0`、`fn_cost=2.0`、`threshold=0.3333`，合成資料）**：
  - `full`：`logistic` `tp=32 fp=1 fn=3 tn=30 P=0.9697 R=0.9143 F1=0.9412`（failures=4）；`rule` `tp=29 fp=4 fn=6 tn=27 P=0.8788 R=0.8286 F1=0.8529`（failures=10）。
  - `ais_only`：`logistic` `tp=32 fp=6 fn=3 tn=25 P=0.8421 R=0.9143 F1=0.8767`（failures=9）；`rule` `tp=30 fp=6 fn=5 tn=25 P=0.8333 R=0.8571 F1=0.8451`（failures=11）。
- **驗證結果（Docker `--network none`）**：
  - `pytest apps/api/tests/test_fusion_ml.py apps/api/tests/test_db_roles.py apps/api/tests/test_openapi.py -v -s`：`35 passed, 21 skipped in 5.02s`（exit 0；skipped 為需 PostgreSQL 之測試案例）。
  - `node:24.24.0-alpine3.25` `generateApiTypes(openapi.json)`：`generateApiTypes OK, chars=36221, lines=1308`（exit 0）。

## C7 Stage 1（M7 Backend）實作摘要

- **雙重方言 Migration 與不可變稽核表**：
  - `apps/api/migrations/0014_workflow_coa.sql`：新增 `workflow_cases`、`action_plans`、`workflow_audit_log` 三表與查詢索引（SQLite + PostgreSQL 共用），維持既有 M1–M4 `events.status` 與 C5 `tasks` 欄位完全相容。
  - `apps/api/migrations/0015_workflow_audit_append_only.{postgresql,sqlite}.sql`：為 `workflow_audit_log` 設立不可變 trigger（阻擋 UPDATE／DELETE，PostgreSQL 另阻擋 TRUNCATE）。
  - `apps/api/db_roles.py`：將 `workflow_audit_log` 註冊為 `_APPEND` 並納入 `_PROTECTED_TABLES`，`workflow_cases` 與 `action_plans` 註冊為 `_UPSERT`。
- **輕量 RBAC、狀態機與民用行動方案核心（`apps/api/workflow/`）**：
  - `rbac.py`：實作 `viewer`／`operator`／`approver`／`admin` 四角色權限矩陣與 `X-Actor-Role` 嚴格解析（缺漏或非法回傳 `403 permission_denied`）；落實職責分離（`operator` 僅可核准 `low` 等級並執行任務，`approver` 可核准 `low`／`medium`／`high` 並執行 SLA 升級，但不直接回填任務執行結果）。
  - `state_machine.py`：實作 `new → triaged → assigned → monitoring → resolved / dismissed` 狀態機（`dismissed` 強制提供合法 `dismissal_reason_code` 且與 `resolved` 皆為終態）、`DEFAULT_SLA_MINUTES`（`high=15`、`medium=60`、`low=240`）與 `is_sla_overdue`。
  - `coa.py`：實作 5 種純民用海事行動方案（`increase_sampling`、`dispatch_uav`、`notify_patrol_vessel`、`contact_port`、`continue_monitoring`），提供可調整並自動正規化的 `CoaWeights`、時間效益／覆蓋增益／合成成本／風險因子明細與依嚴重度調整的 `approval_level`；零武器／交戰／軍事詞彙。
  - `repository.py` & `service.py`：全參數化 `?` 查詢、CAS `rowcount == 1` 防護（狀態轉移、SLA 升級、方案核准／駁回與任務執行更新）；**硬核准規則**：未授權核准於獨立已提交交易寫入 `permission_denied` 稽核紀錄並回傳 HTTP `403`，且絕不建立 `tasks` 資料列；僅在授權核准時原子建立 C5 `tasks` 資料列並綁定 `action_plans.task_id`（若 CAS 失敗則整筆回滾不留孤兒任務）；任務執行結果回填至不可變 `workflow_audit_log` 時間軸。
- **嚴格 REST API、錯誤目錄與 OpenAPI 契約**：
  - `apps/api/errors.py`：於 `ERROR_CATALOG` 新增 `permission_denied`（403）、`workflow_not_found`（404）、`workflow_conflict`（409）、`invalid_workflow_transition`（409）。
  - `apps/api/schemas/workflow.py` & `apps/api/routes/workflow.py`：暴露 10 條路徑／11 個操作（`/api/workflow/rbac/matrix`、`/cases`、`/cases/escalate-sla`、`/cases/{case_id}`、`/cases/{case_id}/transition`、`/cases/{case_id}/plans/recommend`、`/plans/{plan_id}/approve`、`/plans/{plan_id}/reject`、`/tasks/{task_id}/execution`、`/audit`），改自 FastAPI `Request` 讀取 `X-Actor-Role` 以避免 OpenAPI 產生 `in: "header"` 參數，全程零 `additionalProperties: true` 且未使用 `exclusiveMinimum`/`exclusiveMaximum`。
  - 註冊於 `apps/api/main.py`、更新 `apps/api/tests/test_openapi.py` 並於 Docker 內重新匯出 `apps/api/openapi.json`。
- **驗證結果（Docker `--network none`）**：
  - `pytest apps/api/tests/test_workflow_coa.py apps/api/tests/test_db_roles.py apps/api/tests/test_openapi.py -v`（Round-2）：SQLite + PostgreSQL **`67 passed`**／離線 **`38 passed, 29 skipped`**（exit 0；skipped 為需 PostgreSQL 之測試案例）。
  - `node:24.24.0-alpine3.25` `generateApiTypes(openapi.json)`：`generateApiTypes OK, chars=44993, lines=1573`（exit 0）。
  - 安全與民用詞彙掃描（本機路徑／機密／敏感詞）：`security_and_civilian_scan_hits=0`。

## C7 Stage 2（M7 Frontend）實作摘要

- **OpenAPI 型別與 API 契約同步（`apps/web/src/api/{schema.generated,types,client,contract}.ts`）**：
  - 於 Docker `node:24.24.0-alpine3.25`（`--network none`）重新產生 `schema.generated.ts`。
  - 補齊 M6 `/api/fusion/*` 全部 5 個端點與 M7 `/api/workflow/*` 全部 11 個端點的嚴格 TypeScript 型別（零 `any`、零 `@ts-*`）、客戶端函式與 `contract.ts` `ClientOperationContracts`（通過 `allOperationsCovered` 與 `StrictEquals`）。
  - 所有 `/api/workflow/*` 客戶端函式支援選填 `actorRole?: RbacRole` 參數，指定時自動帶上 `X-Actor-Role` HTTP 標頭。
- **三視圖同步決策工作台（`WorkflowWorkbenchSection.tsx`、`WorkflowPage.tsx`、`#/workflow`）**：
  - 於 `App.tsx`／`App.test.tsx` 掛載第 7 個導覽項 `#/workflow`（`工作流與方案`），既有 M1–M5 頁面完全未更動。
  - 提供開發／測試用 RBAC 角色切換器（`viewer`／`operator`／`approver`／`admin`），切換後即時重抓矩陣／案件／明細；前端不隱藏受限按鈕，由後端強制攔截並於 `role="alert"` 顯示 `403 permission_denied`。
  - 同步連動三視圖：（1）**六欄看板**（`new`／`triaged`／`assigned`／`monitoring`／`resolved`／`dismissed`，高亮 `sla_overdue` 與 `escalated` 高嚴重度案件）；（2）**輕量 SVG 空間位置分布圖**（僅繪製有效 `lat`/`lon`，點擊標記同步選取案件，並顯示無座標案件數）；（3）**案件明細／COA 行動方案／任務執行回填／不可變稽核時間軸**（`dismissed` 強制選擇 `dismissal_reason_code`、4 項可調整權重與 5 個民用方案之因子明細、`核准`/`否決` 按鈕與 `formatTime` UTC 稽核時間軸）。
- **測試與驗證結果（Docker `node:24.24.0-alpine3.25`、`--network none`）**：
  - `node scripts/generate-api-types.mjs --check`：**OK（exit 0）**。
  - `./node_modules/.bin/tsc --noEmit`：**OK（exit 0）**。
  - `./node_modules/.bin/vitest run src/components/workflow/WorkflowWorkbenchSection.test.tsx src/App.test.tsx src/api/client.test.ts`：**`3 passed (59 tests)`**（`client.test.ts` 23、`App.test.tsx` 28、`WorkflowWorkbenchSection.test.tsx` 8）。

## C8 Stage 1（M8 Backend）實作摘要

- **情境重播、分層評估與 A/B 比較核心（`apps/api/replay/`，零新增第三方套件）**：
  - `metrics.py`：定義 `SourceLayer`、`FreshnessLayer`、`classify_freshness_layer`（`live <= 900s`、`stale <= 3600s`、其餘 `expired`）、`ReplayObservation`、`LayeredMetrics`、`compute_layered_metrics`（支援 `source`／`freshness`／`source_and_freshness`）；凡混有 `data_mode == "live"` 或 `source_layer != "synthetic"` 一律強制 `performance_claim_allowed = False` 並將偵測效能欄位歸零；`format_evaluation_markdown` 產生含 `source`、`model_version`、`feature_version`、`thresholds`、`report_hash` 與限制聲明之繁體中文 Markdown 報告。
  - `engine.py`：實作 `run_scenario_replay`，以純確定性流程（不存取系統時鐘）串接 M6 合成資料產生／`split_by_vessel`／邏輯迴歸或規則基線與 M7 `recommend_action_plans`，完整重播六階段生命週期（`detection → fusion → event → disposition → action_plan → closure`）並輸出確定性 SHA-256 `report_hash`。
  - `ab_compare.py`：實作 `run_ab_comparison`，於完全相同無船隻洩漏測試切分比較三維度變體（`rule_vs_ml`、`threshold` A vs B、`coa_weights` A vs B），呈現不同 COA 權重導致之 `top_action_type` 差異與結案指標。
- **即時推送與統一 RBAC 稽核遮罩**：
  - `ws.py`：實作執行緒安全 `RealtimeHub`、`RealtimeEventMessage` 與 `get_realtime_hub()` 單例，支援連線註冊、斷線清理、廣播與附時效層級之心跳快照。
  - `audit_masking.py`：整合查詢 `workflow_audit_log`、`event_dispositions`、`track_lineage_events`、`fusion_inference_records` 並依 `parse_iso_ms` 倒序排列；依 `RbacRole` 嚴格套用遮罩（`viewer` 最嚴格 `strict` 且缺漏標頭 fail-closed 退回 `viewer`、`operator` `partial`、`approver` `operational`、`admin` `full`；非法標頭回傳 `403 permission_denied`）。
- **嚴格 REST／WebSocket 端點與 `ontology.py` 型別修正**：
  - 新增 `apps/api/schemas/replay.py`（零 `additionalProperties: true`、零 `exclusiveMinimum`/`exclusiveMaximum`）與 `apps/api/routes/replay.py`（`POST /api/replay/run`、`POST /api/replay/ab-compare`、`GET /api/audit/events`、`WS /api/ws/events`；自 FastAPI `Request` 讀取 `X-Actor-Role`），註冊於 `apps/api/main.py`、同步 `apps/api/tests/test_openapi.py` 並重新產生 `apps/api/openapi.json`。
  - 修正 `apps/api/routes/ontology.py` 既有 4 處 `mypy --strict` 型別錯誤（`LineageEventResponse.model_validate`、`AssociationEvidenceResponse.model_validate`、`TimelineEntryDetailsResponse.model_validate`），維持零行為變更。
- **雙重方言備份／還原腳本與測試**：
  - 新增可執行 `scripts/db_backup.sh` 與 `scripts/db_restore.sh`（支援 `postgresql://` `pg_dump`/`psql --single-transaction` 與 `sqlite:///` Python `sqlite3.Connection.backup` 線上原子備份／還原，零寫死帳密或本機絕對路徑）。
  - 新增 `apps/api/tests/test_replay_and_platform.py`，涵蓋確定性重播、時效分層邊界、真實層禁止宣稱效能、三維度 A/B 比較、四角色＋缺省＋非法 RBAC 遮罩、WebSocket 心跳／ping／廣播／斷線清理與 SQLite 備份還原 round-trip。
- **驗證結果**：
  - **Docker `--network none` pytest（DoD 6 檔）**：`70 passed, 45 skipped in 26.76s`（exit 0；skipped 為需 PostgreSQL 之測試案例）。
  - **`mypy --strict --ignore-missing-imports --allow-untyped-decorators`（`replay`、`routes/replay.py`、`schemas/replay.py`、`routes/ontology.py`、`main.py`）**：`Success: no issues found in 10 source files`（exit 0）。
  - **`node:24.24.0-alpine3.25` `generateApiTypes(openapi.json)`**：`generateApiTypes OK, chars=48829, lines=1704`（exit 0）。
  - **安全與契約掃描（本機路徑／機密／敏感詞／`dict[str, object]`）**：`TOTAL_HITS=0`；OpenAPI `additionalProperties: true`、`exclusiveMinimum`、`exclusiveMaximum`、`in: "header"` 皆為 `0`。

## C8 Stage 2（M8 Frontend & Docs）實作摘要

- **OpenAPI 型別與 API 契約同步（`apps/web/src/api/{schema.generated,types,client,contract}.ts`）**：
  - 於 Docker `node:24.24.0-alpine3.25`（`--network none`）重新產生 `schema.generated.ts`。
  - 補齊 3 個新增 HTTP 端點之嚴格 TypeScript 型別（零 `any`、零 `@ts-*`）、客戶端函式與 `contract.ts` `ClientOperationContracts`：
    - `POST /api/replay/run`（`runReplay`）
    - `POST /api/replay/ab-compare`（`runReplayAbCompare`）
    - `GET /api/audit/events`（`fetchUnifiedAuditEvents`，選填 `actorRole?: RbacRole` 並自動附加 `X-Actor-Role` 標頭）
  - `ApiContractChecks` 維持 `allOperationsCovered`、`noOperationOverlap` 與 `StrictEquals` 編譯期全數通過。
- **WebSocket 即時事件客戶端（`apps/web/src/api/wsClient.ts`、`apps/web/src/api/wsClient.test.ts`）**：
  - 實作 `EventsWebSocketClient`、`createEventsWebSocketClient` 與執行期型別守衛 `parseRealtimeEventMessage`（對齊後端 `RealtimeEventMessage`）。
  - 支援指數退避自動重連（上限鉗制、重連次數限制、成功連線後歸零）、週期性 `ping`/`pong` 心跳與逾時自動斷線重連、資料時效中繼資料追蹤（`lastEventType`、`lastMessageAt`、`lastPositionAt`、`lastAgeS`、`lastStalenessLevel`、`lastDataMode`、`lastSource`、`lastStation`、`lastPayloadSummary`），以及清理所有計時器且不再重連的 `close()`；以包覆式工廠函式接軌標準 `WebSocket`，全程零 `any`。
  - 以假 WebSocket 類別與 `vi.useFakeTimers()` 撰寫 13 項離線單元測試（零網路呼叫）。
- **C7 SVG 座標軸半球標籤修正（`apps/web/src/components/workflow/WorkflowWorkbenchSection.tsx`）**：
  - 新增 `formatLatLabel`／`formatLonLabel` 動態判斷 `°N`/`°S` 與 `°E`/`°W`（並將四捨五入後之 `0.00` 正規化為 `°N`/`°E`），取代原本寫死之 `°N`/`°E`。
- **專案文件更新（`README.md`、`docs/upgrade-progress.md`）**：
  - `README.md` 新增繁體中文（台灣）：民用定位與排除、資料邊界與誠實聲明、外部資料來源目錄與 Attribution（Digitraffic CC BY 4.0、Open Waters ODbL 1.0 / CC0、BarentsWatch NLOD 及僅文件佔位來源）、已知限制（台灣海峽無免費即時源、荷莫茲僅單站、快照可能凍結、官方源僅覆蓋本國水域、公海免費源不存在）、七頁面導覽（含 `#/tracks` 與 `#/workflow`）、可選 `docker-compose.live.yml` 啟用說明，以及 `scripts/db_backup.sh`／`scripts/db_restore.sh` 指令。（**註**：`README.md` 之 `docker-compose.live.yml` 與 Open Waters `ODbL 1.0 / CC0` 敘述已由後續修訂取代／移除，現行文件改為註明 `docker-compose.live.yml` 僅作向後相容保留，且 Open Waters 條款依程式碼標示為 `Aggregated upstream terms (verbatim attribution)`。）
- **驗證結果（Docker `node:24.24.0-alpine3.25`、`--network none`）**：
  - `node scripts/generate-api-types.mjs --check`：**`GEN_CHECK_OK`（exit 0）**。
  - `./node_modules/.bin/tsc --noEmit`：**`TSC_OK`（exit 0，零錯誤）**。
  - `./node_modules/.bin/vitest run`：**`Test Files 24 passed (24)`、`Tests 524 passed (524)`（exit 0）**，含新增 `src/api/wsClient.test.ts`（13 tests）。（**註**：此為 C8 當時紀錄，後續移除 `AIS_MODE` 變更已更新並擴充至 `528 tests`，見文末「後續變更」章節。）
  - `bash .github/scripts/check-pinned-versions.sh`：**`版本固定檢查通過`（exit 0）**。
  - **全庫安全掃描（本機路徑／機密／敏感詞／`apps/web/src` 排除產生檔之 `any`/`@ts-*`/`dangerouslySetInnerHTML`）**：**`TOTAL_SCAN_HITS=0`**。

## 完成狀態與後續可選工作

- **C0–C8 全部完成**：既有基線、AIS 來源架構與真實轉接器、航跡本體與可逆系譜、融合特徵與基準評估、輕量 RBAC 與民用工作流、確定性重播／A/B 比較／WebSocket 客戶端／統一稽核遮罩／備份腳本與公開文件皆已實作並通過上述驗證。
- 後續可選增強（非 C0–C8 阻塞項）：補齊 M6 融合評估／預測專用視覺化頁面、M8 重播與 A/B 比較專用操作頁面，以及針對各階段工作樹執行最終 Gate 審查與合併。

## 後續變更：移除 `AIS_MODE` 環境變數，改為前端即時切換按鈕＋資料庫持久化

- **資料庫與權限（`apps/api/migrations/0016_ais_runtime_mode.sql`、`0017_ais_mode_audit_append_only.{postgresql,sqlite}.sql`、`apps/api/db_roles.py`）**：
  - 新增 `ais_runtime_settings`（單列 `settings_id='default'`，預設離線 `synthetic`）與不可變稽核表 `ais_mode_audit_log`（`mode_changed`／`permission_denied`，PostgreSQL 阻擋 `UPDATE/DELETE/TRUNCATE`，SQLite 阻擋 `UPDATE/DELETE`）。
  - 同步登記至 `RUNTIME_PRIVILEGES` 與 `_PROTECTED_TABLES`。
- **後端與 Docker**：
  - `apps/api/ais_sources/runtime.py` 移除 `AIS_MODE` 環境變數讀取，改提供 `get_persisted_ais_mode`、`set_persisted_ais_mode`、`list_ais_mode_audit` 與 thread-safe `set_runtime_mode`。
  - `apps/api/routes/ais_sources.py` 新增 `POST /api/ais-sources/mode`（自 `Request.headers` 讀取 `X-Actor-Role`：允許 `operator`/`approver`/`admin`，`viewer`／缺漏／無效回傳 `403 permission_denied` 並寫入稽核）；`coverage`/`regions` 維持靜態回應不含 `503`；`status`/`audit` 讀取 DB 持久化狀態與模式稽核。
  - `docker-compose.yml` 併入 `egress` 網路與選用非模式 AIS 環境變數；`.env.example`、`docker-compose.live.yml`、`README.md` 移除 `AIS_MODE`。
- **前端與契約同步**：
  - 重新匯出 `apps/api/openapi.json` 與 `apps/web/src/api/schema.generated.ts`，更新 `types.ts`、`client.ts`（`setAisMode`）、`contract.ts`。
  - 新增 `apps/web/src/rbacRole.tsx`（`RbacRoleProvider` 共用 `X-Actor-Role`）與 `apps/web/src/aisMode.tsx`（`AisModeProvider` 全域狀態同步）。
  - 左側指揮軌（`App.tsx`）與「系統狀態 → AIS 資料來源與覆蓋」（`AisSourcesSection.tsx`、`SystemPage.tsx`）同步提供即時切換按鈕、動態徽章／頁面標題、RBAC 拒絕錯誤提示與模式切換稽核表；`WorkflowPage.tsx` 透過 `useOptionalRbacRole()` 共用角色狀態。
- **驗證結果（Docker）**：
  - 後端 6 檔 SQLite + PostgreSQL 17 整合測試：`107 passed`（唯 `test_openapi.py` 補齊 `_EXPECTED_ERROR_STATUSES` 與靜態回應後單檔重跑 **`20 passed in 5.28s`**，exit 0）。
  - 前端 `node:24.24.0-alpine3.25`（`--network none`）：`generate-api-types.mjs --check` exit 0、`tsc --noEmit` exit 0、`vitest run` **`24 passed / 528 tests`**（exit 0）。
