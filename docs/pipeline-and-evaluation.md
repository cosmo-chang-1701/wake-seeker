# 資料管線、判定規則與事件偵測評估

← 返回 [README](../README.md)

## 資料管線與品質報告

先以標準指令產生合成資料，再執行管線。管線依序執行五個階段，並輸出品質報告（全部為合成資料）。不使用 Docker 時會先套用尚未執行的 migration；使用 Docker 時由 `db-setup` 套用。

使用 Docker（連線 `db` 服務的 PostgreSQL）：

```bash
docker compose run --rm api python -m api.pipeline run --seed 42
```

不使用 Docker（以 SQLite 檔案保存；本機可使用 `--frozen`，CI 與 API 映像則使用 `--locked` 強制驗證 `uv.lock`）：

```bash
export PYTHONPATH=.:apps DATABASE_URL=sqlite:///data/local.db
uv run --frozen python -m simulator --seed 42
uv run --frozen python -m api.pipeline run --seed 42
```

其他用法（`--json` 時標準輸出僅印出 JSON 報告）：

```bash
python -m api.pipeline run --file <批次檔> --json
python -m api.pipeline report --batch-id <批次代號>
python -m api.pipeline stage landing --seed 42
python -m api.pipeline stage normalize --batch-id <批次代號>
python -m api.pipeline stage dedupe_validate --batch-id <批次代號>
python -m api.pipeline stage enrich_correlate --batch-id <批次代號>
python -m api.pipeline stage serve --batch-id <批次代號>
```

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
| `late_arrival` | 自身收件被標記為補傳者 |
| `missing_value` | 隔離原因含缺值的不重複訊息 |
| `quarantined` | 進入 `quarantine` 的不重複訊息 |
| `time_corrected` | 自身收件的時鐘校正量不為 0 者 |
| `format_normalized` | 自身收件經格式正規化者 |
| `valid` | 保留筆存在於該來源型別表的不重複訊息（不在對帳檔內） |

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

以上數值在 [apps/api/config/pipeline.toml](../apps/api/config/pipeline.toml) 的 `[correlation]`。權重、中性分數、占比與信心門檻須介於 0 與 1（權重合計 1，中等級門檻不高於高等級門檻），否則無法載入設定。

### `implausible_jump` 判定規則

同一 MMSI 相鄰兩筆定位的推估航速超過船型上限的 3 倍，即為跳變。兩筆時間相同時算不出航速，相距超過 `same_time_tolerance_m`（500 公尺，經驗值）同樣視為跳變，事件沒有推估航速。跳變後 1 小時內回到原軌跡不另計一次。`same_time_tolerance_m` 與倍率 `jump_speed_factor` 在 [apps/api/config/pipeline.toml](../apps/api/config/pipeline.toml) 的 `[enrichment]`。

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

上述條件與結束代碼適用於 `python -m eval.run`，其對帳檔每次重新產生，缺少任一類注入標籤即以代碼 2 結束。`GET /api/evaluation/report` 只評單一批次，逐類型標示是否達門檻。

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
