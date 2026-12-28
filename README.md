# Harbor Signal Platform

本機可執行的海事感測資料平台。目標是將模擬感測站回傳的原始訊號，經保存、清洗、正規化、品質檢核與跨來源關聯，轉換為態勢地圖與事件工作台。

**本專案的所有資料皆為合成資料**，不代表任何真實船舶、感測站或事件。

## 目前狀態

已完成里程碑 M1 至 M4：

- 模擬器：以固定亂數種子產生 24 小時合成批次（含異常注入）與 ground truth 對帳檔。
- 管線：Landing、Normalize、Dedupe & Validate、Enrich & Correlate、Serve 五個階段；不合格資料移入 `quarantine`。
- 事件：`dark_target`、`ais_gap`、`implausible_jump`、`station_degraded` 候選事件（系統只提出候選，不自動處置），以及規則式分類器與推論紀錄。
- 品質報告：可由命令列或 API 取得，並與 ground truth 對帳。
- 評估：多種子評估腳本量測事件偵測的 precision 與 recall，API 另提供單一批次的評估報告。
- `api`：REST API，涵蓋匯入、管線執行、查詢與人工處置。
- `web`：工作台的態勢總覽（首頁）、態勢地圖、事件清單、資料管線與系統狀態五個頁面。
- 交付：`docker compose up --build` 一鍵啟動並自動載入示範用合成資料；CI 驗證測試、建置與啟動。

完整需求與里程碑見 [docs/SPEC.md](docs/SPEC.md)。

## 目錄結構

```text
apps/
  api/          FastAPI 服務、資料管線、設定檔、SQL migration 與測試
  simulator/    合成資料模擬器
  web/          React + Vite + TypeScript 前端
eval/           評估腳本、評估設定與測試
data/
  raw/          模擬器產生的合成原始批次（不納入版控）
  ground_truth/ 模擬器問題注入對帳檔（不納入版控）
docs/SPEC.md    系統規格書
```

## 標準指令

需要 Docker 與 Docker Compose。

```bash
docker compose up --build                                  # 一鍵啟動完整系統
docker compose run --rm api pytest                         # 執行後端測試
docker compose run --rm api python -m simulator --seed 42  # 產生合成資料
docker compose run --rm api python -m eval.run             # 執行評估報告
```

啟動後開啟 <http://localhost:8080>，首頁為態勢總覽；示範用合成資料的載入方式見下節。如需改用其他 port，可設定 `WEB_PORT`：

```bash
WEB_PORT=9090 docker compose up --build
```

也可將 `.env.example` 複製為 `.env` 後修改其中的值。

`data/raw/` 與 `data/ground_truth/` 會掛載至 `api` 容器，模擬器寫出的批次與對帳檔可直接在本機查看。容器預設以 UID/GID `1000` 執行；若 `id -u` 的結果不是 1000，請在 `.env` 設定 `APP_UID` 與 `APP_GID`。

## 啟動時自動載入的示範資料

`docker compose up --build` 啟動後，一次性服務 `demo-data` 會在 `api` 健康後檢查資料庫：若為空，就以亂數種子 `DEMO_SEED`（預設 `42`）產生合成資料並執行完整管線，同時寫出兩個檔案：

- `data/raw/seed-42.jsonl`：合成原始批次。
- `data/ground_truth/seed-42.json`：對帳檔，品質報告對帳與評估報告需要它。

檔名中的數字隨種子而變。載入完成前工作台是空的；若一直沒有資料，請查看 `docker compose logs demo-data`。資料庫已有其他資料時不會載入。

背景啟動可用 `docker compose up --build -d`。請不要加上不指定服務的 `--wait`：`demo-data` 執行完即結束，Compose 可能因此回報失敗。

停用自動載入（空字串）或改用其他種子：

```bash
DEMO_SEED= docker compose up --build    # 停用
DEMO_SEED=7 docker compose up --build   # 改用種子 7
```

也可寫在 `.env`。**切換種子需要空的資料庫**，已載入資料時改 `DEMO_SEED` 不會有任何作用。下列指令會刪除資料庫 volume，**本機資料庫內的所有資料（含匯入批次、事件處置與稽核紀錄）都會消失**：

```bash
docker compose down -v
```

若本機使用者的 UID 不是 `1000` 且未設定 `APP_UID`／`APP_GID`，資料仍會載入資料庫，但上述兩個檔案寫不進 `data/`，品質報告對帳與評估報告因此無法使用。依[標準指令](#標準指令)一節設定後重新執行 `docker compose up --build`，即會補回檔案。

不使用 Docker 啟動時不會自動載入資料。

## 升級既有資料庫

資料庫若是在加入 `station_degraded` 事件之前建立的，升級後請依下列步驟處理（全部為合成資料）：

1. 重新建置並啟動（`docker compose up --build`）。資料表結構在啟動時自動更新，事件處置狀態與稽核紀錄保留。
2. **對每一個批次**依序重跑 `enrich_correlate`、再重跑 `serve`。可在工作台的資料管線頁按各階段的重跑按鈕，或用命令列（批次代號可由資料管線頁或 `GET /api/batches` 查得）：

   ```bash
   docker compose run --rm api python -m api.pipeline stage enrich_correlate --batch-id <批次代號>
   docker compose run --rm api python -m api.pipeline stage serve --batch-id <批次代號>
   ```

   不使用 Docker 時，讓後端繼續執行，另開第二個終端機（`DATABASE_URL` 須與後端相同）：

   ```bash
   export PYTHONPATH=.:apps DATABASE_URL=sqlite:///data/local.db
   uv run --frozen python -m api.pipeline stage enrich_correlate --batch-id <批次代號>
   uv run --frozen python -m api.pipeline stage serve --batch-id <批次代號>
   ```

   重跑完成前，含非 `online` 心跳的批次不會有 `station_degraded` 事件，品質報告的關聯統計顯示為無法取得，評估報告回 409。
3. 以相同種子重新產生對帳檔（示範資料不會自動覆寫既有的對帳檔）。此指令會同時覆寫原始批次與對帳檔。只有當資料庫中的批次是由目前版本模擬器的原始輸出產生時，重新產生的原始批次內容才相同；若批次是在模擬器原始輸出最後一次變更之前載入的，新對帳檔將對不上該批次，請先備份 `data/raw/` 與 `data/ground_truth/` 內的檔案，或改用空資料庫重新開始（`docker compose down -v` 會刪除所有資料，含處置與稽核紀錄）。

   ```bash
   docker compose run --rm api python -m simulator --seed 42  # 改用載入時的種子
   ```

   不使用 Docker 時，在第二個終端機執行：

   ```bash
   PYTHONPATH=.:apps uv run --frozen python -m simulator --seed 42
   ```

   舊的對帳檔沒有站台標籤，重新產生前，品質報告的事件筆數比較與評估報告都不含 `station_degraded`。

## 匯入自己的批次

示範資料之外的批次可經 API 手動匯入。以下以合成資料示範；因一個資料庫建議只放一個種子，請先以 `DEMO_SEED= docker compose up --build` 在空資料庫上啟動，再於另一個終端機依序執行：

```bash
# 1. 產生合成批次（寫到 data/raw/seed-42.jsonl）
docker compose run --rm api python -m simulator --seed 42

# 2. 上傳批次檔；回應中的 batch_id 用於下一步
curl --data-binary @data/raw/seed-42.jsonl \
  -H 'Content-Type: application/x-ndjson' \
  'http://localhost:8080/api/ingest/batch?source_name=seed-42.jsonl'

# 3. 執行管線
curl -H 'Content-Type: application/json' \
  -d '{"batch_id":"<batch_id>"}' \
  http://localhost:8080/api/pipeline/run

# 4. 查詢品質報告與對帳結果
curl 'http://localhost:8080/api/quality/report?batch_id=<batch_id>'
```

最後開啟 <http://localhost:8080> 使用工作台。自己的批次沒有對應的對帳檔時，品質報告仍可取得，但對帳狀態為 `no_ground_truth`。上傳必須用 `--data-binary`（`-d` 會移除換行）。重複上傳同一檔案不會新增資料（回應的 `new_count` 為 0）。

也可以不經 API，改用命令列執行管線，見[資料管線與品質報告](#資料管線與品質報告)。

## REST API

路徑以 `/api` 開頭者由 `web` 服務反向代理到後端。回應為 JSON。標示「擴充」的五個端點不在 [docs/spec/06-rest-api.md](docs/spec/06-rest-api.md) 的清單中。

| 方法與路徑 | 說明 | 參數 |
|---|---|---|
| `GET /healthz` | 健康檢查（僅在 `api` 服務上，`web` 不代理） | |
| `POST /api/ingest/batch` | 匯入原始訊息批次（只做落地），回傳 `batch_id` | 內容為 JSONL，`Content-Type: application/x-ndjson`，上限 50 MiB；`source_name` |
| `POST /api/pipeline/run` | 對已匯入的批次執行管線，回傳 `run_id` | JSON：`batch_id`、`stage`（選填） |
| `GET /api/pipeline/runs` | 管線執行紀錄與各階段筆數、耗時；失敗訊息僅回傳可公開的內容 | `batch_id`、`limit`、`offset` |
| `GET /api/batches`（擴充） | 已匯入批次與各階段最新狀態（`success`、`failed`、`stale`、`not_run`），新者在前 | `limit`（1–200，預設 20）、`offset` |
| `GET /api/quality/report` | 批次品質報告與對帳結果 | `batch_id`（必填） |
| `GET /api/evaluation/report`（擴充） | 單一批次的事件偵測評估（合成資料）：各事件類型的 TP、FP、FN、precision、recall 與是否達門檻；沒有對帳檔時 `status` 為 `no_ground_truth`，舊版對帳檔沒有站台標籤時不列 `station_degraded` | `batch_id`（必填） |
| `GET /api/vessels` | 船舶清單與最新位置 | |
| `GET /api/vessels/{mmsi}/track` | 船舶軌跡（含品質標記） | `from`、`to` |
| `GET /api/detections`（擴充） | RF 偵測與其關聯結果 | `from`、`to`、`correlation_status`、`limit`、`offset` |
| `GET /api/events` | 事件清單 | `status`、`type`、`batch_id`、`include_superseded`、`limit`、`offset` |
| `GET /api/events/{event_id}`（擴充） | 事件明細：判定依據、關聯紀錄與原始訊息、軌跡片段、稽核紀錄 | |
| `POST /api/events/{event_id}/disposition` | 寫入人工處置與稽核紀錄（成功回 201） | JSON：`status`、`expected_status`、`operator_role`、`note` |
| `GET /api/stations` | 感測站狀態與心跳 | |
| `GET /api/models` | 模型版本與推論統計 | |
| `GET /api/dashboard/summary` | 即時計算的總覽指標 | |
| `GET /api/quarantine`（擴充） | 隔離資料、原因與原始訊息 | `batch_id`、`limit`、`offset` |

事件資料含 `station_id`（僅 `station_degraded` 事件有值，其 `mmsi` 為 `null`）；`lat`、`lon` 可能為 `null`（站台未列於座標設定時）。

`from`、`to` 為含時區的 ISO 8601 時間，兩端皆含。`stage` 可為 `normalize`、`dedupe_validate`、`enrich_correlate`、`serve`；省略時依序執行這四個階段，指定單一階段時，回應的 `stale_stages` 列出之後必須接著重跑的階段。

### 錯誤格式

```json
{"error": {"code": "pipeline_busy", "message": "另一個管線正在執行中，請稍後再試"}}
```

| HTTP 狀態 | `code` |
|---|---|
| 404 | `not_found`、`batch_not_found`、`vessel_not_found`、`event_not_found` |
| 405 | `method_not_allowed` |
| 409 | `pipeline_busy`、`stage_prerequisite`、`event_status_conflict`、`event_not_current` |
| 413 | `payload_too_large` |
| 415 | `unsupported_media_type` |
| 422 | `invalid_request`、`invalid_batch` |
| 500 | `pipeline_failed`、`ground_truth_invalid`、`internal_error` |
| 502、503、504 | `upstream_unavailable`、`database_unavailable`、`upstream_timeout` |
| 其他 HTTP 錯誤 | `http_error` |

`GET /api/evaluation/report` 在下列情況回 409 `stage_prerequisite`：該批次的管線階段尚未全部成功或已過期；持有該批次部分內容的其他批次有同樣情形；或持有非 `online` 心跳的批次缺少現行站台關聯（見[升級既有資料庫](#升級既有資料庫)）。503 `database_unavailable` 除了無法連線資料庫，也可能是 SQLite 鎖等待逾時（資料庫忙碌），稍後重送即可。

同一時間只允許一個管線執行，匯入也算在內；此時另外送出的匯入與管線執行請求會收到 409 `pipeline_busy`，稍後重送即可，查詢類請求不會因此被拒。使用 SQLite 時這個鎖只在單一行程內有效（例如命令列與 API 同時執行時不會互相回報忙碌）。管線在請求內同步執行，回應時即已完成。

## 工作台

全部頁面都標示「合成資料」。

- **態勢總覽**（`#/overview`，首頁）：監測船舶數、待確認事件、感測站健康與資料品質分數等指標卡、事件趨勢圖，以及待處理事件的快速跳轉。
- **態勢地圖**：船舶最新位置、選取船舶的軌跡、RF 偵測點、事件與 `dark_target` 不確定範圍圈，可開關圖層，並可從地圖處置事件。地圖只載入最新的 500 筆 RF 偵測；尚未完成關聯的偵測顯示為「尚未關聯」。座標完全相同的事件（例如同一站台的多次異常）圖示會環狀散開。（`#/map`）
- **事件清單**：依類型與狀態篩選；展開後可看判定依據、證據鏈（關聯紀錄與原始訊息）、信心值組成（僅比對到 AIS 的 RF-AIS 關聯有）、AIS 軌跡片段（`dark_target` 與 `station_degraded` 事件沒有）與稽核軌跡。（`#/events`）
- **資料管線**（`#/pipeline`）：批次清單、各階段筆數與耗時、品質報告對帳結果、`quarantine` 隔離資料檢視，以及單階段重跑。
- **系統狀態**（`#/system`）：感測站心跳與時鐘偏移、模型版本與推論統計，以及合成資料的評估報告（precision／recall）。
- **示範角色**：頁首可切換值班操作員、資料工程師、系統管理員。角色只會記錄在稽核紀錄中，不是權限控管；系統沒有帳號與登入，請勿對外公開服務。

地圖底圖的圖磚取自 OpenStreetMap，需要瀏覽器能連上網際網路；圖磚無法載入時改顯示經緯度格線。

### 處置與稽核

- 事件初始狀態為待確認（`pending`），可處置為已確認（`confirmed`）、誤報（`false_positive`）或持續觀察（`monitoring`）；新狀態不可與目前狀態相同。
- 請求須附上操作員看到的 `expected_status`；若事件已被他人變更，回 409 且不寫入。
- 已失效（非現行）的事件不可處置。
- 每次處置與狀態變更在同一交易寫入稽核表，稽核紀錄只能新增，不可修改或刪除。備註上限 1000 字。
- 管線重跑後，事件狀態與稽核紀錄保留。

## 指標定義（API）

- **感測站健康**：取每站最新的心跳。逾時指該心跳比所有站點中最新的心跳早超過 300 秒（以資料時間為基準，不看系統時鐘；門檻為經驗值，見 [apps/api/config/service.toml](apps/api/config/service.toml)）。
  - `offline`：回報 `offline` 或已逾時。
  - `degraded`：未逾時且回報 `degraded`。
  - `healthy`：其餘情況。
- **資料品質分數**：`valid ÷（valid + quarantined）`，以資料庫中所有批次的相異訊息計算，重複上傳不影響分數；沒有任何訊息時為 `null`。規格未定義此分數，此為本專案的約定。
- **事件趨勢**：以最新資料時間所在的小時為最後一桶，往前共 24 個小時桶。

## 使用限制

- RF-AIS 關聯與 AIS 空窗偵測以單一批次檔為範圍，一個檔案應涵蓋一段完整的觀測期間。
- 模擬器的各個種子共用相同的 MMSI 與日期；為了讓地圖可讀，一個資料庫只匯入一個種子。
- `station_degraded` 只依心跳回報的狀態判定。站台停止回報時，只有靜默前的異常心跳不足門檻筆數（含完全沒有異常心跳）才不會產生事件；已達門檻時仍會提出事件，但事件止於最後一筆異常心跳，不含之後的靜默時間。
- 站台異常期間以單一批次的內容計算（含與其他批次重複、由其他批次持有的心跳）。內容不重疊的批次檔彼此不合併，任一批次內不足門檻筆數時該批次不提出事件。內容重疊的後到批次會讀到重疊部分，但先前批次的事件不更新，同一次中斷可能在每個批次各有一個事件。
- 上述情況會讓內容重疊批次的評估報告低估 precision 或 recall：對帳檔只有一次中斷，評分卻可能計入兩個事件，多出者算誤報；若兩個事件各自的時間重疊都不足，還會算漏報。
- 跨批次延續時，事件的起始時間與持續時間自本批次的第一筆異常心跳起算，異常心跳數等筆數則涵蓋本批次可見的整段期間。
- 感測站座標是合成的設定值，不代表任何真實地點；未列於設定的站台，其事件出現在事件清單但不會畫在地圖上。
- 頁面與 `GET /api/evaluation/report` 的評估只涵蓋一個批次；是否通過多種子門檻以 `python -m eval.run` 為準。

## 資料管線與品質報告

先以標準指令產生合成資料，再執行管線。管線會套用尚未執行的 migration、依序執行五個階段，並輸出品質報告（全部為合成資料）。

使用 Docker（連線 `db` 服務的 PostgreSQL）：

```bash
docker compose run --rm api python -m api.pipeline run --seed 42
```

不使用 Docker（以 SQLite 檔案保存）：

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

階段順序為 `landing` → `normalize` → `dedupe_validate` → `enrich_correlate` → `serve`。重跑某一階段後，其後各階段的結果即過期，必須依上述順序接著重跑（例如重跑 `normalize` 後，依序重跑 `dedupe_validate`、`enrich_correlate`、`serve`）。`landing` 只增不改，重跑不影響下游。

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

### 尚未偵測的情況

- 停止回報前的異常心跳不足門檻筆數（含完全沒有）的站台靜默。
- 跨越兩個內容不重疊批次檔的 AIS 空窗或候選事件。
- 批次結束時仍未恢復的 AIS 空窗。

### `station_degraded` 判定規則

同一站台連續至少 3 筆非 `online` 的心跳即提出一個候選事件。`online` 心跳結束該段期間；相鄰兩筆心跳相隔超過 300 秒也視為中斷，不併為同一段。事件起訖為本批次持有的第一筆異常心跳到收尾心跳（恢復的 `online` 心跳；沒有時為最後一筆異常心跳）。筆數門檻 `station_min_heartbeats` 與間隔門檻 `heartbeat_silence_s` 皆為經驗值，感測站的合成座標（`events.station_positions`）也在同一個檔案 [apps/api/config/pipeline.toml](apps/api/config/pipeline.toml)。

## 事件偵測評估

```bash
docker compose run --rm api python -m eval.run             # 執行評估報告
```

不使用 Docker 時：

```bash
PYTHONPATH=.:apps uv run --frozen python -m eval.run
PYTHONPATH=.:apps uv run --frozen python -m eval.run --seeds 3 5 8 --json --output <檔案>
```

每個種子在臨時目錄產生合成批次，只把原始批次交給使用臨時 SQLite 資料庫的管線，管線完成後才讀取 ground truth 評分；不使用 `DATABASE_URL` 與 `data/`。門檻與預設種子在 [eval/config.toml](eval/config.toml)。相同種子的 `--json` 輸出逐位元組一致。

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
- 每個種子的每一筆現行事件都能經 `subject` 關聯與正規化紀錄追溯到原始訊息。

| 結束代碼 | 意義 |
|---|---|
| 0 | 通過 |
| 1 | 未達門檻（分母為 0 亦同） |
| 2 | 使用或處理錯誤 |

上述條件與結束代碼適用於 `python -m eval.run`，其對帳檔每次重新產生，缺少任一類注入標籤即以代碼 2 結束。`GET /api/evaluation/report` 只評單一批次，逐類型標示是否達門檻。

### 結果的解讀限制

- 評估資料全部為合成資料；注入的無 AIS 目標產生在遠離一般船舶活動的區域。這些結果不能用來推估真實資料上的表現。
- `ais_gap` 與 `implausible_jump` 的分數是迴歸檢查，不是準確度估計：注入的異常與正常行為差距很大。
- `station_degraded` 的分數同樣只是迴歸檢查：判定規則與注入方式幾乎一一對應。注入的中斷固定為 40 分鐘、只回報 `degraded`、且一定恢復；因此這個分數沒有驗證到 `offline` 心跳、接近筆數門檻的短中斷、以靜默結束或未恢復的中斷、未列於座標設定的站台，以及內容重疊的批次。

## 持續整合

[.github/workflows/ci.yml](.github/workflows/ci.yml) 在推送到 `main` 與 pull request 時執行（資料皆為合成資料）：

- `backend`：分三個分片平行執行 `pytest`，每個分片都帶 PostgreSQL 服務，工作上限 6 分鐘。
  - `core`：排除另外兩個分片後的所有測試。
  - `reconcile`：`apps/api/tests/test_reconcile.py`。
  - `simulator-eval`：`apps/simulator` 與 `eval` 的測試，並執行 `python -m eval.run` 多種子關卡。
- `frontend`：型別檢查、測試與建置。
- `images`：在 3 分鐘上限內執行 `docker compose up --build --detach`，經 `web` 的 port 等到示範資料的事件出現，確認該批次對帳結果為 `matched` 且首頁可開啟，`demo-data` 以非零代碼結束時立即失敗；之後執行 `docker compose build`。失敗時印出 Compose 日誌。

## 不使用 Docker 啟動

需要的工具同下一節。在兩個終端機分別啟動後端與前端（以 SQLite 保存合成資料）：

```bash
# 後端：http://127.0.0.1:8000，啟動時自動套用 migration
PYTHONPATH=.:apps DATABASE_URL=sqlite:///data/local.db \
  uv run --frozen uvicorn api.main:app --port 8000

# 前端開發伺服器：/api 會代理到 127.0.0.1:8000
npm --prefix apps/web ci
npm --prefix apps/web run dev
```

開啟前端開發伺服器顯示的網址（預設 <http://localhost:5173>）。匯入資料的 `curl` 指令與上文相同，將 `http://localhost:8080` 改為 `http://127.0.0.1:8000`。

## 不使用 Docker 執行測試

需要 [uv](https://docs.astral.sh/uv/)（Python 3.12）與 Node.js（`^20.19.0` 或 `>=22.12.0`；容器與 CI 使用 24）。

```bash
# 後端測試（未設定 TEST_DATABASE_URL 時，PostgreSQL 案例會略過）
uv run --frozen pytest

# 連同 PostgreSQL 一起測試；測試僅使用臨時 schema，結束即刪除
TEST_DATABASE_URL=postgresql://<使用者>:<密碼>@<主機>:5432/<資料庫> \
  REQUIRE_POSTGRES_TESTS=1 uv run --frozen pytest

# 模擬器與評估腳本
PYTHONPATH=.:apps uv run --frozen python -m simulator --seed 42
PYTHONPATH=.:apps uv run --frozen python -m eval.run

# 前端型別檢查與建置
npm --prefix apps/web ci
npm --prefix apps/web run typecheck
npm --prefix apps/web run test
npm --prefix apps/web run build
```

`docker compose run --rm api pytest` 已帶入 `TEST_DATABASE_URL`，會一併執行 PostgreSQL 案例。

## 授權

[MIT License](LICENSE)
