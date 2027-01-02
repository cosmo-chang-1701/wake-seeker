# 升級進度紀錄

本文件追蹤民用海事態勢感知平台的階段性升級基線與檢查點狀態。所有驗證皆在隔離容器與零外部網路條件下執行，資料採合成或去識別化測試夾具。

## 檢查點總覽

| 檢查點 | 項目 | 狀態 | 備註 |
| --- | --- | --- | --- |
| C0 | 既有系統唯讀基線盤點 | 完成 | 已於 Docker 容器完成後端與評估基線驗證 |
| C1 | AIS 資料來源介面、`SyntheticAdapter`、時效與冷凍快照閘門（A-1） | 完成 | 通過 Gate 與 Reviewer 三項微調修訂 |
| C2 | 全球覆蓋網格、具名海域與 AIS 來源路由器（A-2） | 完成 | 待 Gate 確認；已套用 4 項 Reviewer 微調，Docker `--network none` 33 passed、`mypy --strict` 通過 |
| C3 | 真實來源轉接器（Digitraffic／Open Waters／BarentsWatch） | 未開始 | 待後續階段啟動 |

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

## 待辦與後續邊界

- C3（真實來源轉接器）與後續檢查點尚未開始，皆不在 C2 範圍內。
