# 升級進度紀錄

本文件追蹤民用海事態勢感知平台的階段性升級基線與檢查點狀態。所有驗證皆在隔離容器與零外部網路條件下執行，資料採合成或去識別化測試夾具。

## 檢查點總覽

| 檢查點 | 項目 | 狀態 | 備註 |
| --- | --- | --- | --- |
| C0 | 既有系統唯讀基線盤點 | 完成 | 已於 Docker 容器完成後端與評估基線驗證 |
| C1 | AIS 資料來源介面、`SyntheticAdapter`、時效與冷凍快照閘門（A-1） | 完成 | 通過 Gate 與 Reviewer 三項微調修訂 |
| C2 | 真實來源轉接器與網格／跨換日線拆分 | 未開始 | 待後續階段啟動 |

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

## 待辦與後續邊界

- C2（真實來源轉接器與網格／跨換日線拆分）尚未開始；C2–C3 與其他後續檢查點皆不在 C1 範圍內。
