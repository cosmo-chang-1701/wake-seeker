# 資料管線、判定規則與事件偵測評估

← 返回 [README](../README.md)

## 資料管線與品質報告

先以標準指令產生合成資料，再執行管線。管線依序執行五個階段，並輸出品質報告（支援合成資料與真實 AIS 模式；真實模式透過 M5 橋接函式 `ais_batch_to_raw_batch` 將外部 `AisBatch` 轉為 `RawBatch`，詳見下述）。`python -m api.pipeline` 會無條件呼叫 `apply_migrations(database)`：在 SQLite 或管理帳號下會自動套用尚未執行的 migration；在 Docker 的受限執行期角色下則不執行 DDL，僅驗證 schema 是否為最新，若結構落後會報錯並指示改以管理帳號執行 `python -m api.db_setup`。

即時與合成資料總開關 `AisMode`（`synthetic`／`live`）持久化於資料庫 `ais_runtime_settings`，可透過 `POST /api/ais-sources/mode` 切換（需 `X-Actor-Role` 為 `operator`、`approver` 或 `admin`，`viewer` 或缺漏標頭會被拒絕並寫入 `ais_mode_audit_log`）。透過 `apps/api/ais_sources/bridge.py` 的 `ais_batch_to_raw_batch` 橋接時，`raw_messages.source` 仍維持 `"ais"`，`sog`／`cog` 缺值保留 `null` 不偽造 `0.0`；整批判定為 `frozen_snapshot` 時回傳空訊息並阻擋下游寫入。

使用 Docker（連線 `db` 服務的 PostgreSQL；若缺少批次檔，CLI 會拋出 `FileNotFoundError`，故須先產生合成批次）：

```bash
docker compose run --rm api python -m simulator --seed 42
docker compose run --rm api python -m api.pipeline run --seed 42
```

不使用 Docker（以 SQLite 檔案保存；本機可使用 `--frozen`，CI 與 API 映像則使用 `--locked` 強制驗證 `uv.lock`）：

```bash
export PYTHONPATH=.:apps DATABASE_URL=sqlite:///data/local.db
uv run --frozen python -m simulator --seed 42
uv run --frozen python -m api.pipeline run --seed 42
```

其他用法（`--json` 時標準輸出僅印出 JSON 報告，階段進度改輸出至標準錯誤）：

```bash
python -m api.pipeline run --seed 42 --raw-dir <原始目錄> --ground-truth-dir <對帳目錄> --json
python -m api.pipeline run --file <批次檔> --ground-truth-dir <對帳目錄> --json
python -m api.pipeline report --batch-id <批次代號> --ground-truth-dir <對帳目錄> --json
python -m api.pipeline stage landing --seed 42 --raw-dir <原始目錄>
python -m api.pipeline stage landing --file <批次檔>
python -m api.pipeline stage normalize --batch-id <批次代號>
python -m api.pipeline stage dedupe_validate --batch-id <批次代號>
python -m api.pipeline stage enrich_correlate --batch-id <批次代號>
python -m api.pipeline stage serve --batch-id <批次代號>
```

CLI 的文字報告標題依 `data_mode` 誠實顯示為「資料品質報告（合成資料）」或「資料品質報告（真實模式・無對帳）」；真實模式下另列出 `RF 資料來源`、`不可用事件型別` 與時效統計（`stale`／`expired`）。

階段順序為 `landing` → `normalize` → `dedupe_validate` → `enrich_correlate` → `serve`。重跑某一階段後，其後各階段的結果即過期，必須依上述順序接著重跑（例如重跑 `normalize` 後，依序重跑 `dedupe_validate`、`enrich_correlate`、`serve`）。`landing` 只增不改，重跑不影響下游。重跑不產生重複的事件與資料；執行紀錄與推論紀錄則逐次新增（見[已知限制](limitations-and-ci.md#管線與執行)）。

每個階段的資料與其成功紀錄在同一交易提交：紀錄寫不進去時，該階段的資料一併回滾；已完成的先前階段保留。`serve` 會移除已沒有任何有效定位的船舶（例如重跑後定位全數移入 `quarantine`）；重跑到 `serve` 之前，船舶清單仍列出舊資料，但其軌跡查詢回 404 `vessel_not_found`。

`run` 與 `report` 的結束代碼如下；`stage` 只會回傳 0 或 2。

| 代碼 | 意義 |
|---|---|
| 0 | 與 ground truth 完全一致 |
| 1 | 不一致（含收支不平衡），報告會列出差異 |
| 2 | 使用或處理錯誤（缺檔、未知批次、未設定 `DATABASE_URL` 等） |
| 3 | 找不到對應的對帳檔（以批次檔的 SHA-256 認定） |

### 指標定義

指標以「批次 × 來源（`ais`、`rf`、`heartbeat`）」計算，描述該批次檔本身，不受資料庫中其他批次影響。「自身收件」指本批次內同一（來源, 內容雜湊）最早收到的一筆。所有數字皆由查詢即時計算。

| 指標 | 定義 |
|---|---|
| `received` | 本批次的原始訊息筆數 |
| `unique` | 本批次不同的（來源, 內容雜湊）數 |
| `duplicate` | `received − unique` |
| `late_arrival` | 自身收件被標記為補傳者（到達延遲 `>= late_arrival_threshold_s`，預設 `600` 秒即 10 分鐘，含等號；見 `[normalize]`） |
| `missing_value` | 隔離原因含缺值的不重複訊息 |
| `quarantined` | 進入 `quarantine` 的不重複訊息 |
| `time_corrected` | 自身收件的時鐘校正量不為 0 者 |
| `format_normalized` | 自身收件經格式正規化者 |
| `valid` | 保留筆存在於該來源型別表的不重複訊息（不在對帳檔內） |

品質報告頂層另包含以下模式與時效欄位（定義於 [apps/api/pipeline/quality.py](../apps/api/pipeline/quality.py)）：

| 欄位 | 說明 |
|---|---|
| `data_mode` | `"synthetic"` 或 `"live"`（依批次內唯一 AIS 原始訊息的 `ais_source` 欄位判斷；`synthetic` 布林欄位即 `data_mode == "synthetic"`） |
| `rf_available` | 本批次是否含 RF 偵測來源（合成模式或 `sources.rf.received > 0` 為 `true`；真實 AIS-only 批次為 `false`） |
| `unavailable_event_types` | 因缺少來源而不可用的事件型別清單；真實 AIS-only 批次固定為 `["dark_target", "ais_gap", "station_degraded"]` |
| `stale_count` | 批次唯一 AIS 原始訊息中 `staleness_level == "stale"` 的筆數 |
| `expired_count` | 批次唯一 AIS 原始訊息中 `staleness_level == "expired"` 的筆數 |

每個來源須滿足 `received = duplicate + valid + quarantined`。`received` 與 `unique` 比對筆數；其餘對帳指標須筆數與成員（內容雜湊）皆相同。

`time_corrected` 另外要求套用的偏移量是對帳檔注入給該站台的偏移量。偏移量不符的訊息同時列在「缺少」與「多出」（樣本各最多 10 筆），因此同一雜湊兩邊都出現代表校正量錯誤。同一站台注入多個偏移量時，套用到另一期間的值不會被偵測出來；對帳檔沒有 `injections.clock_offset` 時略過這項檢查。

**關聯成功率**（回應的 `correlation.success_rate`）以整個批次計算，不分來源，也不與對帳檔比對：

- 分母 `evaluated`：本批次內容中通過驗證的 RF 偵測數（含由其他批次持有的重複內容）。
- 分子 `matched`：其中現行 RF-AIS 關聯為已配對者。`success_rate = matched ÷ evaluated`。
- 沒有可評估的偵測（`evaluated` 為 0）時，`success_rate` 為 `null`。
- 無法取得時 `correlation.status` 為 `not_available`，`success_rate` 為 `null`，`reason` 說明原因：`normalize` 至 `serve` 有階段尚未成功或已過期、有 RF 偵測缺少現行關聯或關聯到已移出的 AIS 定位，或站台事件尚未完成現行處理。

這是配對到 AIS 的比例，不是配對正確率；沒有發送 AIS 的目標本來就不應配對。系統偵測不到的情形見[尚未偵測的情況](limitations-and-ci.md#尚未偵測的情況)。

### RF-AIS 關聯規則

- AIS 定位在時間窗（±120 秒）內，依航速、航向推算到偵測時刻後，距偵測點不超過關聯距離門檻（150 公尺加 1.5 倍定位不確定度）的船舶才是候選。
- 同一艘船有多筆符合時，取空間分數與時間分數加權（權重 0.40 與 0.15）最高的一筆，不只看距離；同分時依序取時間差、距離較小者。信心值以該筆計算，多艘候選取信心值最高者。
- 指紋歷史由同指紋的其他偵測投票（各投給距離最近的候選船，不含自己）。只有得票最多的船唯一、總票數至少 2 且其占比至少 0.5，才視為指紋指向該船；同票時不指向任何船。信心值的指紋分數仍依各船得票占比計算。
- 這些規則的限制（沒有指紋的偵測、指紋歷史採用較晚的偵測）見[關聯與事件](limitations-and-ci.md#關聯與事件)。

以上數值在 [apps/api/config/pipeline.toml](../apps/api/config/pipeline.toml) 的 `[correlation]`，全部預設值如下。權重、中性分數、占比與信心門檻須介於 0 與 1（四項權重合計 1，中等級門檻不高於高等級門檻），否則無法載入設定。

| 參數（`[correlation]`） | 預設值 | 說明 |
|---|---|---|
| `time_window_s` | `120` | 關聯時間窗半寬（秒，±120 秒） |
| `gate_base_m` | `150.0` | 關聯距離門檻基本值（公尺） |
| `gate_uncertainty_factor` | `1.5` | 距離門檻隨 `position_uncertainty_m` 放大的倍率 |
| `weight_spatial` | `0.40` | 空間分數權重 |
| `weight_temporal` | `0.15` | 時間分數權重 |
| `weight_fingerprint` | `0.30` | 指紋歷史分數權重 |
| `weight_course` | `0.15` | 航向一致性分數權重 |
| `neutral_score` | `0.5` | 缺乏指紋歷史或航向資訊時的中性分數 |
| `high_threshold` | `0.8` | 信心等級 `high` 門檻 |
| `medium_threshold` | `0.5` | 信心等級 `medium` 門檻 |
| `fingerprint_min_support` | `2` | 指紋歷史至少需要的票數 |
| `fingerprint_min_share` | `0.5` | 指紋歷史最高票 MMSI 至少需要的占比 |
| `course_lookback_s` | `3600` | 航向一致性參考同指紋前次偵測的最長回看時間（秒） |

`dark_target` 候選與分類器參數在同檔的 `[events]` 與 `[classifier]`（未關聯的 RF 偵測須滿足 `signal_strength_dbm > dark_signal_threshold_dbm` 且未作為 `ais_gap` 佐證）：

| 區段與參數 | 預設值 | 說明 |
|---|---|---|
| `[events].dark_signal_threshold_dbm` | `-80.0` | 列為 `dark_target` 候選的訊號強度門檻（dBm，嚴格大於） |
| `[events].gap_nearby_m` | `5000.0` | 無指紋偵測距推算位置的鄰近距離門檻（公尺） |
| `[events].gap_min_rf` | `1` | 產生 `ais_gap` 事件至少需要的 RF 佐證筆數 |
| `[events].gap_track_points` | `10` | `ais_gap` 事件附帶的中斷前、後軌跡點數上限 |
| `[events].station_min_heartbeats` | `3` | 產生 `station_degraded` 事件至少需要的非 `online` 心跳筆數 |
| `[classifier].noise_floor_dbm` | `-95.0` | 訊號分數為 0 的強度基準（dBm） |
| `[classifier].strong_signal_dbm` | `-65.0` | 訊號分數為 1 的強度基準（dBm） |

### `implausible_jump` 判定規則

同一 MMSI 相鄰兩筆定位的推估航速超過船型上限的 `jump_speed_factor`（`3.0` 倍），即為跳變。兩筆時間相同時算不出航速，相距超過 `same_time_tolerance_m`（`500.0` 公尺，經驗值）同樣視為跳變，事件沒有推估航速。跳變後 `jump_return_window_s`（`3600` 秒，即 1 小時）內回到原軌跡不另計一次。未知船型採用 `default_max_speed_kn`（`30.0` 節）；已知船型上限定義於 `[enrichment.max_speed_kn]`：

| 船型（`[enrichment.max_speed_kn]`） | 上限（節） |
|---|---|
| `cargo` | `25.0` |
| `tanker` | `20.0` |
| `fishing` | `20.0` |
| `passenger` | `40.0` |
| `tug` | `20.0` |

上述參數與 `ais_gap_threshold_s`（`1800` 秒）、`heartbeat_silence_s`（`300` 秒）皆定義於 [apps/api/config/pipeline.toml](../apps/api/config/pipeline.toml) 的 `[enrichment]`。

### `station_degraded` 判定規則

同一站台連續至少 3 筆非 `online` 的心跳即提出一個候選事件。`online` 心跳結束該段期間；相鄰兩筆心跳相隔超過 300 秒也視為中斷，不併為同一段。事件起訖為本批次持有的第一筆異常心跳到收尾心跳（恢復的 `online` 心跳；沒有時為最後一筆異常心跳）。筆數門檻 `station_min_heartbeats` 與間隔門檻 `heartbeat_silence_s` 皆為經驗值，感測站的合成座標（`events.station_positions`）也在同一個檔案 [apps/api/config/pipeline.toml](../apps/api/config/pipeline.toml)。

### `ais_gap` 的 RF 佐證

AIS 空窗超過 30 分鐘且至少有 1 筆 RF 佐證才提出事件。偵測時間須落在空窗之內，且未關聯到他船；另須符合下列其中一種：

- **指紋佐證**：指紋歷史指向該船（見[RF-AIS 關聯規則](#rf-ais-關聯規則)；同票的偵測兩種佐證都不成立），且偵測位置滿足任一條件：
  - 與空窗兩端連線上的推算位置相距不超過 `gap_nearby_m`（5000 公尺）；
  - 由空窗兩端都到得了：與每一端的距離，不超過「航速 × 與該端的時間差」加上該偵測的關聯距離門檻。航速取船型上限與空窗兩端推估航速中較大者。
- **鄰近佐證**：偵測沒有指紋、未關聯到任何船舶，且距推算位置不超過 `gap_nearby_m`。

### 時間檢核與時鐘校正

- 事件時間（時鐘校正後）比接收時間晚超過 `future_tolerance_s`（120 秒）的訊息，以 `future_timestamp` 移入 `quarantine`。心跳以自身回報的偏移量校正後判定。
- 心跳的 `clock_offset_ms` 絕對值超過 `clock_offset_max_ms`（3600000，即 1 小時）時隔離。
- 已隔離的心跳不會用來校正任何訊息。
- 訊息套用同一站台回報時間不晚於它的最近一筆有效心跳的偏移量。時鐘快超過 120 秒的站台，在第一筆有效心跳之前（依回報時間）且晚於接收時間超過 120 秒的訊息會被隔離。心跳扣除自身回報的偏移量後仍晚於接收時間超過 120 秒時，心跳本身也會被隔離。

兩個門檻皆為經驗值，在 [apps/api/config/pipeline.toml](../apps/api/config/pipeline.toml) 的 `[validation]`。

#### 隔離原因與 `[validation]` 邊界參數

`dedupe_validate` 階段（[apps/api/pipeline/validation.py](../apps/api/pipeline/validation.py)）共可能產生 7 種隔離原因：

| 隔離原因 | 觸發條件 |
|---|---|
| `malformed_payload` | 原始 `payload` 非合法 JSON 物件（含 `NaN`、`Infinity` 或解析失敗） |
| `missing_value` | 必填欄位為缺漏或 `null`（`fingerprint_id` 為選填除外） |
| `invalid_value` | 型別錯誤、空字串、含不可儲存字元、MMSI 非 9 位數字或心跳 `status` 非允許值（`online`／`degraded`／`offline`） |
| `out_of_range` | 數值（經緯度、航速、航向、頻率、訊號強度、定位不確定度、時鐘偏移或緩衝筆數）超出合理邊界 |
| `too_long` | 文字欄位字元數超過 `text_max_length` |
| `invalid_timestamp` | 時間欄位無法解析為有效時間戳 |
| `future_timestamp` | 校正後事件時間晚於接收時間超過 `future_tolerance_s` |

`[normalize]` 與 `[validation]` 邊界參數預設值（[apps/api/config/pipeline.toml](../apps/api/config/pipeline.toml)）：

| 參數 | 預設值 | 說明 |
|---|---|---|
| `coordinate_decimals` | `5` | 座標精度小數位數（`[normalize]`） |
| `late_arrival_threshold_s` | `600` | 補傳判定門檻（秒，`[normalize]`，含等號 `>=`） |
| `epoch_milliseconds_threshold` | `100_000_000_000` | 區分秒與毫秒 Epoch 時間戳的門檻（`[normalize]`） |
| `latitude_min` / `latitude_max` | `-90.0` / `90.0` | 緯度合法閉區間 |
| `longitude_min` / `longitude_max` | `-180.0` / `180.0` | 經度合法閉區間 |
| `sog_min` / `sog_max` | `0.0` / `102.2` | AIS 航速合法閉區間（節） |
| `cog_min` / `cog_max_exclusive` | `0.0` / `360.0` | 航向合法半開區間 `[0.0, 360.0)` |
| `freq_mhz_min_exclusive` / `freq_mhz_max` | `0.0` / `300000.0` | RF 頻率合法區間 `(0.0, 300000.0]` MHz |
| `signal_strength_dbm_min` / `signal_strength_dbm_max` | `-200.0` / `100.0` | 訊號強度合法閉區間（dBm） |
| `position_uncertainty_m_min_exclusive` / `position_uncertainty_m_max` | `0.0` / `100000.0` | 定位不確定度合法區間 `(0.0, 100000.0]` 公尺 |
| `text_max_length` | `128` | 文字欄位最大字元數 |
| `clock_offset_max_ms` | `3_600_000` | 站台時鐘偏移絕對值上限（毫秒，1 小時） |
| `future_tolerance_s` | `120` | 校正後事件時間允許晚於接收時間的上限（秒） |

#### M5 AIS 時效分級與冷凍快照閘門（`StalenessThresholds`）

外部真實 AIS 批次在進入管線前，由 [apps/api/ais_sources/staleness.py](../apps/api/ais_sources/staleness.py) 執行時效分級。**定位年齡一律僅以 `position_at` 相對於評估時刻計算**（不使用 `received_at`），避免剛擷取的舊快取被誤判為即時。

| 參數（`StalenessThresholds`） | 預設值 | 說明 |
|---|---|---|
| `live_max_age_s` | `900.0` | `<= 15 分鐘` 歸類為 `live` |
| `stale_max_age_s` | `3600.0` | `> 15 分鐘` 且 `<= 60 分鐘` 歸類為 `stale`；超過則為 `expired` |
| `frozen_median_age_s` | `3600.0` | 批次年齡中位數嚴格大於 60 分鐘時標記 `frozen_snapshot`，阻擋下游即時態勢與管線橋接 |

時鐘校正的限制見[資料與時間](limitations-and-ci.md#資料與時間)。

## 事件偵測評估

```bash
docker compose run --rm api python -m eval.run             # 執行評估報告
```

不使用 Docker 時：

```bash
PYTHONPATH=.:apps uv run --frozen python -m eval.run
PYTHONPATH=.:apps uv run --frozen python -m eval.run --seeds 3 5 8 --json --output <檔案>
```

每個種子在臨時目錄產生合成批次，只把原始批次交給使用臨時 SQLite 資料庫的管線，管線完成後才讀取 ground truth 評分；不使用 `DATABASE_URL` 與 `data/`。門檻與預設種子在 [eval/config.toml](../eval/config.toml)。相同種子的 `--json` 輸出逐位元組一致。

### 比對規則

| 事件類型 | 計分單位 | 正確（TP）的條件 |
|---|---|---|
| `dark_target` | RF 偵測 | 事件的偵測編號屬於任一注入的無 AIS 目標 |
| `ais_gap` | 空窗 | MMSI 相同且時間重疊（交集／聯集）不低於 `gap_min_iou`；依重疊度由高到低配對，空窗與事件各只用一次 |
| `implausible_jump` | 跳變回報 | 事件錨點的原始內容雜湊與注入者相同 |
| `station_degraded` | 站台中斷 | 站台代號相同且時間重疊（交集／聯集）不低於 `gap_min_iou`；配對方式同 `ais_gap`，中斷與事件各只用一次 |

其他事件一律為誤報（FP），包含落在 AIS 空窗 RF 上的 `dark_target`，以及同一單位的第二個事件；沒有對應事件的注入單位為漏報（FN）。`precision = TP / (TP + FP)`、`recall = TP / (TP + FN)`，分母為 0 時為 `null`。彙總值由各種子的筆數加總後計算。

### 通過條件

以下全部成立才通過：

- 四種事件的彙總 precision 與 recall 皆達門檻。
- `dark_target` 在每一個種子的 precision 與 recall 皆達門檻。
- 每個種子的每一筆現行事件都能經 `subject` 關聯與正規化紀錄追溯到原始訊息；`ais_gap` 事件還必須能經 `evidence`（RF 佐證）關聯與正規化紀錄追溯到原始訊息。

| 結束代碼 | 意義 |
|---|---|
| 0 | 通過 |
| 1 | 未達門檻（分母為 0 亦同） |
| 2 | 使用或處理錯誤 |

上述條件與結束代碼適用於 `python -m eval.run`，其對帳檔每次重新產生，缺少任一類注入標籤即以代碼 2 結束。`GET /api/evaluation/report` 只評單一批次，逐類型標示是否達門檻。現行該端點仍固定回傳 `synthetic=True`，且不含 `unavailable_event_types` 或 `performance_claim_allowed` 欄位（缺乏對帳檔時回傳 `status="no_ground_truth"`、`scores=[]`）；真實 AIS-only 批次缺少 RF 與站台心跳所致之不可用事件清單（`dark_target`、`ais_gap`、`station_degraded`）改於 `GET /api/quality/report` 與 `GET /api/ais-sources/status` 的 `unavailable_event_types` 揭露，而 `performance_claim_allowed = false` 僅標記於 M6 風險評估與 M8 分層重播輸出。

### 無 AIS 目標的放置類別

每個種子注入 7 個無 AIS 目標：

| 類別 | 數量 | 放置方式 |
|---|---|---|
| `remote` | 4 | 遠離船舶活動海域 |
| `lane` | 2 | 在船舶活動海域內小幅漂移 |
| `near_vessel` | 1 | 每次偵測都在某艘船真實位置旁 500–2000 公尺的固定位移處 |

`python -m eval.run` 的報告另列各類別的 recall（以偵測筆數計），僅供參考，不影響通過判定；評估 API 與系統狀態頁沒有這項分列。

### 量測結果（合成資料）

`python -m eval.run` 的結果為通過。模型 `rule-baseline 1.0+0423ba5a`（特徵版本 `rf-features-2`），種子 505、101、202、303、404，門檻 precision ≥ 0.8、recall ≥ 0.8、`ais_gap` 與 `station_degraded` 時間重疊 ≥ 0.5。模擬器版本以種子 42 原始批次的 SHA-256 識別（`454c3aca1e92baf73a5924c9d061e560c617322b9512360e7f5a8228b37baa9e`，由 [apps/simulator/tests/test_simulator.py](../apps/simulator/tests/test_simulator.py) 固定）。

五個種子的彙總：

| 事件類型 | TP | FP | FN | precision | recall |
|---|---|---|---|---|---|
| `dark_target` | 121 | 1 | 18 | 0.992 | 0.871 |
| `ais_gap` | 15 | 0 | 0 | 1.000 | 1.000 |
| `implausible_jump` | 15 | 0 | 0 | 1.000 | 1.000 |
| `station_degraded` | 15 | 0 | 0 | 1.000 | 1.000 |

`dark_target` 各放置類別（彙總）：

| 類別 | TP | FN | recall |
|---|---|---|---|
| `remote` | 79 | 3 | 0.963 |
| `lane` | 34 | 2 | 0.944 |
| `near_vessel` | 8 | 13 | 0.381 |

加入 `lane` 與 `near_vessel` 之前，同樣五個種子的 `dark_target` 彙總 recall 為 0.963，現在為 0.871。

### 結果的解讀限制

- 評估資料全部為合成資料，這些分數對真實資料上的表現沒有任何說明力。
- `remote` 目標附近沒有船舶，只會因訊號弱（不強於 -80 dBm）而漏報。
- 落在某艘船關聯距離門檻內的目標會被關聯到該船，依規則定義即不會提出 `dark_target`。
- 訊號強度範圍是自訂常數且有利於無 AIS 目標：船舶為 -95 至 -60 dBm，無 AIS 目標為 -82 至 -45 dBm。
- precision 在結構上偏高：模擬的 RF 定位誤差至多為不確定度的 0.98 倍，關聯距離門檻則是 150 公尺加 1.5 倍不確定度，時間窗內有 AIS 的船舶偵測容易關聯成功，不會被誤判為無 AIS 目標。
- 沒有指紋、也沒有關聯到船舶的無 AIS 目標偵測，若落在某段 AIS 空窗的推算位置附近，會成為該空窗的佐證，不再提出 `dark_target`。
- `lane` 與 `near_vessel` 的參數在量測前就已固定。
- `near_vessel` 的 recall 只來自 5 個目標（每個種子 1 個，共 21 筆偵測），不是精確的估計值。
- `ais_gap` 與 `implausible_jump` 的分數是迴歸檢查，不是準確度估計：注入的異常與正常行為差距很大。
- `station_degraded` 的分數同樣只是迴歸檢查：判定規則與注入方式幾乎一一對應。注入的中斷固定為 40 分鐘、只回報 `degraded`、且一定恢復；因此這個分數沒有驗證到 `offline` 心跳、接近筆數門檻的短中斷、以靜默結束或未恢復的中斷、未列於座標設定的站台，以及內容重疊的批次。
- 模擬器的下列選擇有利於偵測，可能使分數偏高：
  - 位置跳變只注入在前後各一個回報間隔內都沒有折返的時刻，沿航向垂直方向位移；跳變點與前後各一筆 AIS 不注入缺值。
  - AIS 空窗內的該船 RF 偵測不足 3 筆時會補到 3 筆（事件只需 1 筆佐證）；空窗固定為 2 小時（門檻為 30 分鐘），兩端的 AIS 不注入缺值；空窗與跳變抽在不同船舶。
  - 船舶定速直線航行、到海域邊界才折返，AIS 座標、航速與航向沒有量測誤差（僅四捨五入）。
  - 每個發射源固定使用一個不重複的指紋，不會誤認，只有約 10 % 的偵測沒有指紋。
  - 沒有注入雜訊或虛假的 RF 偵測，每一筆都來自船舶或無 AIS 目標。

系統本身的限制另見[已知限制](limitations-and-ci.md#已知限制)。

## M6 融合特徵、軌跡預測與異常偵測

M6 模組（`apps/api/fusion/`）提供版本化融合特徵字典、純 Python 確定性風險評分基線、短期軌跡外推與五類異常候選偵測。

### 與 M1–M4 管線分類器的命名區分

兩套規則基線用途、輸入特徵與版本標識彼此獨立，閱讀報告與推論紀錄時須加以區分：

| 層級 | 模型名稱 | 版本 | 特徵版本 | 用途與輸出 |
|---|---|---|---|---|
| M1–M4 資料管線分類器（`apps/api/pipeline/classifier.py`） | `rule-baseline` | `1.0+<設定雜湊>`（現行基準 `1.0+0423ba5a`） | `rf-features-2` | 針對未關聯或已關聯 RF 偵測分類為 `known_vessel`／`unknown_target`／`noise` |
| M6 融合風險評分基線（`apps/api/fusion/models.py`） | `rule_baseline` | `rule-1.0.0` | `fusion-features-1` | 依 16 項（或無 RF 時 12 項）融合特徵輸出線性風險機率與貢獻因子歸因 |
| M6 融合 ML 基線（`apps/api/fusion/models.py`） | `logistic_baseline` | `logreg-1.0.0` | `fusion-features-1` | 純 Python L2 正則化邏輯迴歸（預設 `l2_lambda=0.05`、`learning_rate=0.2`、`epochs=250`） |

### 特徵字典與無 RF 降級（`fusion-features-1`）

`FEATURE_VERSION = "fusion-features-1"`（[apps/api/fusion/features.py](../apps/api/fusion/features.py)）共定義 16 項特徵，分為 5 群組：

- **AIS 行為（`ais_behavior`，5 項）**：`sog_kn`、`speed_delta_kn`、`course_change_deg`、`dwell_minutes`、`distance_to_shore_km`
- **RF 訊號（`rf_signal`，4 項）**：`rf_signal_dbm`、`rf_detection_count`、`rf_uncertainty_m`、`rf_fingerprint_similarity`
- **測站健康（`station_health`，1 項）**：`station_health_score`
- **時空上下文（`spatiotemporal`，3 項）**：`ais_gap_minutes`、`hour_sin`、`hour_cos`
- **時效與來源（`freshness_provenance`，3 項）**：`position_age_s`、`is_official_source`、`rf_missing`

在無 RF 的 `ais_only` 降級模式下，上述 4 項 RF 訊號特徵嚴格維持 `null`（JSON 中保留 `null`，禁止填入任何合成數值），並將 `rf_missing` 設為 `1.0`；`full` 模式模型拒絕接受 `rf_available=False` 的資料。評估切分支援無洩漏之 `by_vessel`（跨船驗證）與 `by_time`（前向時間外推）。

### 風險閾值與真實模式聲明

`cost_adjusted_threshold(fp_cost, fn_cost)` 以 `fp_cost / (fp_cost + fn_cost)` 計算決策閾值，並安全箝制於 `[0.05, 0.95]`。`RiskConfig`（[apps/api/fusion/risk.py](../apps/api/fusion/risk.py)）預設值如下：

- `fp_cost = 1.0`、`fn_cost = 2.0`（對應預設閾值約 `0.333333`）
- `high_margin = 0.2`（`high` 等級門檻為 `min(0.95, threshold_used + high_margin)`）
- `performance_claim_allowed`：僅當 `data_mode == "synthetic"` 時為 `true`；真實模式（`live`）一律為 `false` 並附誠實聲明。

### 五類異常候選偵測（`AnomalyConfig`）

[apps/api/fusion/anomalies.py](../apps/api/fusion/anomalies.py) 提供五類確定性異常候選偵測（僅供人工覆核），`AnomalyConfig` 預設值如下：

| 異常類型 | 預設閾值參數 |
|---|---|
| `ais_gap` | `ais_gap_min_s = 1800.0`（30 分鐘） |
| `abnormal_dwell` | `abnormal_dwell_min_s = 7200.0`、`abnormal_dwell_radius_m = 500.0`、`abnormal_dwell_max_sog_kn = 1.0` |
| `sudden_speed_drop` | `sudden_speed_drop_min_delta_kn = 8.0`、`sudden_speed_drop_max_window_s = 900.0` |
| `loitering` | `loitering_min_duration_s = 3600.0`、`loitering_max_radius_m = 1200.0`、`loitering_min_path_to_radius_ratio = 2.0`、`loitering_min_points = 3` |
| `rendezvous` | `rendezvous_max_distance_m = 500.0`、`rendezvous_max_time_diff_s = 600.0`、`rendezvous_max_sog_kn = 3.0` |

### 短期軌跡預測與中斷外推

[apps/api/fusion/prediction.py](../apps/api/fusion/prediction.py) 提供大圓航向外推與不確定橢圓半徑計算：

- `predict_track_positions`：預設 `horizons_s = (300, 900, 1800)`、`speed_sigma_kn = 1.5`、`drift_sigma_m_per_min = 40.0`。
- `assess_coasting`：預設 `coasting_threshold_s = 1800.0`、`speed_sigma_kn = 1.5`、`drift_sigma_m_per_min = 40.0`；中斷時間大於門檻時標記 `is_coasting = true` 並產生純民用海事再獲取建議。

### 相關 API 端點（`/api/fusion/*`）

- `GET /api/fusion/feature-dictionary`：查詢 `fusion-features-1` 完整特徵字典與 `ais_only` 資格。
- `POST /api/fusion/evaluate`：於相同切分上比較 `logistic_baseline` 與 `rule_baseline`。
- `POST /api/fusion/predict-track`：執行 `predict_track_positions` 與選擇性的 `assess_coasting`。
- `POST /api/fusion/analyze-risk`：執行可解釋風險評估並選擇性寫入稽核資料表。
- `GET /api/fusion/inferences`：分頁查詢已持久化的推論稽核紀錄。

## M8 情境重播、分層評估與 A/B 比較

M8 模組（`apps/api/replay/`）以確定性重播引擎串接偵測、融合、事件、人工處置、行動方案與結案六個生命週期階段，並提供分層誠實評估與三維度 A/B 比較。

### 情境重播與分層指標

`run_scenario_replay`（[apps/api/replay/engine.py](../apps/api/replay/engine.py)）於合成切分上依序產生 `detection` → `fusion` → `event` → `disposition` → `action_plan` → `closure` 步驟紀錄與確定性 `report_hash`（預設 `seed = 42`、`sample_count = 120`、`fp_cost = 1.0`、`fn_cost = 2.0`、`use_ml = True`）。

分層評估（[apps/api/replay/metrics.py](../apps/api/replay/metrics.py)）支援 `source`、`freshness` 與 `source_and_freshness` 維度：

- **時效分層閾值**（僅依據 `position_at` 年齡）：`DEFAULT_LIVE_MAX_AGE_S = 900.0`（`<= 900` 秒為 `live`）、`DEFAULT_STALE_MAX_AGE_S = 3600.0`（`<= 3600` 秒為 `stale`，其餘或缺失／負值為 `expired`）。
- **效能宣稱閘門（`performance_claim_allowed`）**：僅當分層內全部樣本皆為 `data_mode == "synthetic"` 且 `source_layer == "synthetic"` 時為 `true`；真實資料層一律為 `false`，Markdown 報告不輸出 Precision／Recall／F1 宣稱值（標記為 `N/A`）。

### 三維度 A/B 比較

`run_ab_comparison`（[apps/api/replay/ab_compare.py](../apps/api/replay/ab_compare.py)）於完全相同且無船隻洩漏的測試切分上比較以下三個維度（共 6 個變體）：

| 維度（`kind`） | 變體說明 | 預設參數 |
|---|---|---|
| `rule_vs_ml` | `rule_baseline` 對照 `ml_logistic` | 皆使用 `cost_adjusted_threshold(1.0, 2.0)` 與預設 `CoaWeights` |
| `threshold` | 閾值 A 對照閾值 B（皆使用邏輯迴歸模型） | `threshold_a = 0.35`、`threshold_b = 0.65` |
| `coa_weights` | 行動方案權重 A（覆蓋率優先）對照權重 B（成本／速度優先） | 欄位順序 `(coverage_weight, speed_weight, cost_weight, risk_weight)`：基準 `(0.35, 0.25, 0.20, 0.20)`；A `(0.65, 0.15, 0.05, 0.15)`；B `(0.10, 0.25, 0.45, 0.20)` |

### 相關 API 端點（`/api/replay/*`）

- `POST /api/replay/run`：執行 `run_scenario_replay`，回傳完整步驟、整體與分層指標、限制聲明、Markdown 報告與 `report_hash`。
- `POST /api/replay/ab-compare`：執行 `run_ab_comparison`，回傳 6 個變體指標、`winner_by_f1` 與摘要。
