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

模擬器指令會覆寫同一種子的原始批次與對帳檔。**資料庫裡若有舊版模擬器產生的批次（其對帳檔的 `injections.dark_target` 沒有 `placement` 欄位），請不要重新產生該對帳檔**：新檔案對不上該批次（見[升級既有資料庫](#升級既有資料庫)）。

### 網路開放範圍

本系統**沒有登入機制**，預設只接受本機連線：`web` 只發布在 `127.0.0.1`，`db` 與 `api` 不發布任何埠。要從區網的其他裝置使用，下列兩個變數都要設定（可寫在 `.env`）：

- `WEB_BIND`：`web` 發布的位址，預設 `127.0.0.1`。
- `EXTRA_ALLOWED_HOSTS`：對方網址列使用的主機名稱或 IP（IPv6 加方括號，不含埠號，多個值以空格分隔）。`localhost`、`127.0.0.1`、`[::1]` 一律允許。

```bash
# 192.168.1.10 為範例，請換成本機的區網 IP
WEB_BIND=0.0.0.0 EXTRA_ALLOWED_HOSTS=192.168.1.10 docker compose up --build
```

**警告：開放之後，任何連得到此埠的人都能讀取、匯入與處置資料**，僅可在可信任的網路使用。

其他 Host 名稱的請求回 400 `host_not_allowed`。`api` 本身也做這項檢查，因此不使用 Docker 時，直接送到 API 的請求同樣適用；經前端開發伺服器的請求由 Vite 自己的 Host 檢查把關，不讀 `EXTRA_ALLOWED_HOSTS`。`EXTRA_ALLOWED_HOSTS` 含不合法的值（例如萬用字元或埠號）時，服務無法啟動。

經 `web` 的請求中，只有 `POST /api/ingest/batch` 可接受至多 50 MiB 的內容；其他 `/api` 請求上限為 64 KiB，超過回 413 `payload_too_large`。

### 容器限制

`docker-compose.yml` 為各容器設定資源上限：

| 服務 | 記憶體 | 行程與執行緒數 |
|---|---|---|
| `api`、`demo-data` | 2 GiB | 256 |
| `db` | 1 GiB | 200 |
| `web` | 256 MiB | 512 |

`docker compose run` 啟動的 `api` 容器套用相同上限。所有容器另移除全部 Linux capability 並啟用 `no-new-privileges`。上限用來避免單一容器耗盡主機資源，不保證任何負載都足夠。`web` 在處理請求時才向 Docker 內建 DNS 解析 `api`，只重建 `api` 容器時不必重啟 `web`。

### 資料目錄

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

若本機使用者的 UID 不是 `1000` 且未設定 `APP_UID`／`APP_GID`，資料仍會載入資料庫，但上述兩個檔案寫不進 `data/`，品質報告對帳與評估報告因此無法使用。依[標準指令](#標準指令)一節設定後重新執行 `docker compose up --build`，即會補回檔案（僅限以目前版本模擬器產生的批次）。

不使用 Docker 啟動時不會自動載入資料。

## 升級既有資料庫

本節適用於由舊版建立的資料庫（以下皆為合成資料）。凡是舊版建立的資料庫，都依下述步驟重跑即可：重跑不會產生重複紀錄，事件處置狀態與稽核紀錄保留。對帳檔 `data/ground_truth/seed-<種子>.json` 中 `injections.dark_target` 的項目沒有 `placement` 欄位（舊版產生的種子 42 原始批次，SHA-256 也與[量測結果](#量測結果合成資料)所列不同），代表批次由舊版模擬器產生；但**有這個欄位不代表不需要重跑**。

目前版本改變了時間檢核、RF-AIS 關聯、跳變與 `ais_gap` 佐證規則（見[時間檢核與時鐘校正](#時間檢核與時鐘校正)、[RF-AIS 關聯規則](#rf-ais-關聯規則)、[`implausible_jump` 判定規則](#implausible_jump-判定規則)、[`ais_gap` 的 RF 佐證](#ais_gap-的-rf-佐證)），特徵版本也改為 `rf-features-2`，只重新啟動服務不會改變既有批次的結果。另外，舊版的 `web` 發布在所有網路介面，目前版本預設只綁 `127.0.0.1`；原本從區網使用的人，需依[網路開放範圍](#網路開放範圍)設定 `WEB_BIND` 與 `EXTRA_ALLOWED_HOSTS`。

### 示範資料：清空重來

只用示範資料時，這是最簡單的做法。先備份或移除 `data/raw/` 與 `data/ground_truth/` 內的舊檔案（`.gitkeep` 除外），再清空資料庫並重新啟動。**`docker compose down -v` 會刪除資料庫 volume，本機資料庫內的所有資料（含匯入批次、事件處置與稽核紀錄）都會消失。**

```bash
docker compose down -v
docker compose up --build
```

### 保留既有資料：重跑管線

1. 重新建置並啟動。資料表結構在啟動時自動更新（含新增處置證據快照欄位的 migration `0008`），事件處置狀態與稽核紀錄保留。後續步驟要在服務執行中進行，請以 `-d` 背景啟動（或另開第二個終端機）：

   ```bash
   docker compose up --build -d
   ```

2. **對每一個批次**執行完整管線（依序重跑 `normalize`、`dedupe_validate`、`enrich_correlate`、`serve`），由最早匯入的批次開始。資料管線頁與 `GET /api/batches` 的清單都是新者在前，所以要由下往上做。在工作台的資料管線頁選取批次後按「執行完整管線」，或呼叫 API 且不帶 `stage`。資料管線頁只列最新的 20 個批次；批次更多時，請以 `GET /api/batches?limit=200` 查詢代號，並用 API 重跑：

   ```bash
   curl -H 'Content-Type: application/json' -d '{"batch_id":"<批次代號>"}' \
     http://localhost:8080/api/pipeline/run
   ```

   不使用 Docker 時，將 `http://localhost:8080` 改為 `http://127.0.0.1:8000`。

   舊版批次沒有新版本的特徵，只重跑 `serve` 會失敗（500 `pipeline_failed`）；新的關聯與特徵由 `enrich_correlate` 產生，須在 `serve` 之前執行。

   新的時間規則套用到既有資料後，時鐘快的站台在第一筆有效心跳之前的訊息可能被隔離，判定條件見[時間檢核與時鐘校正](#時間檢核與時鐘校正)。

3. 批次之間有重複內容時，全部完成後**再對每一個批次重跑一次 `serve`**（按「服務與事件」的「重跑此階段」，或在上述請求加上 `"stage":"serve"`）。`serve` 會參考其他批次現行的 `ais_gap` 佐證；只跑一輪時，尚未重跑的批次仍保有舊規則的佐證，可能使某筆偵測既不在 `ais_gap` 事件、也沒有 `dark_target` 事件。只有一個批次，或批次內容互不重疊時，可略過這一步。
4. **不要重新產生舊版批次的對帳檔**，請保留原有檔案：目前的模擬器以相同種子產生的內容不同，新對帳檔對不上舊批次，而模擬器指令會同時覆寫原始批次與對帳檔。建立於加入 `station_degraded` 事件之前的對帳檔沒有站台標籤，這類批次的品質報告事件筆數比較與評估報告因此不含 `station_degraded`，重新產生對帳檔無法補回。

重跑前後的差異：

- RF-AIS 關聯的信心值多半會上升（不一定）。沒有指紋、且距離門檻內有多艘船的偵測，可能改關聯到另一艘船。
- 舊版留下、已沒有任何有效定位的船舶，要到 `serve` 重跑後才會從船舶清單移除。
- 請先重跑完成再處置事件。升級後、重跑前所做的處置，保存的是舊結果的證據快照，重跑後可能顯示為「處置後證據已變更」。
- 升級前的處置沒有證據快照。

加入 `station_degraded` 事件之前建立的資料庫，在重跑完成前，含非 `online` 心跳的批次不會有 `station_degraded` 事件，品質報告的關聯統計顯示為無法取得，評估報告回 409。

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

路徑以 `/api` 開頭者由 `web` 服務反向代理到後端。回應為 JSON。標示「擴充」的八個端點不在 [docs/spec/06-rest-api.md](docs/spec/06-rest-api.md) 的清單中。

| 方法與路徑 | 說明 | 參數 |
|---|---|---|
| `GET /healthz` | 健康檢查（僅在 `api` 服務上，`web` 不代理） | |
| `POST /api/ingest/batch` | 匯入原始訊息批次（只做落地），回傳 `batch_id` | 內容為 JSONL，`Content-Type: application/x-ndjson`，上限 50 MiB；`source_name` |
| `POST /api/pipeline/run` | 對已匯入的批次執行管線，回傳 `run_id` | JSON：`batch_id`、`stage`（選填） |
| `GET /api/pipeline/runs` | 管線執行紀錄與各階段筆數、耗時；失敗訊息僅回傳可公開的內容 | `batch_id`、`limit`（1–200，預設 20）、`offset` |
| `GET /api/batches`（擴充） | 已匯入批次與各階段最新狀態（`success`、`failed`、`stale`、`not_run`），新者在前 | `limit`（1–200，預設 20）、`offset` |
| `GET /api/quality/report` | 批次品質報告與對帳結果 | `batch_id`（必填） |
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
| `GET /api/models` | 模型版本與推論統計 | |
| `GET /api/dashboard/summary` | 即時計算的總覽指標 | |
| `GET /api/quarantine`（擴充） | 隔離資料、原因與原始訊息 | `batch_id`、`limit`（1–500，預設 100）、`offset` |

事件資料含 `station_id`（僅 `station_degraded` 事件有值，其 `mmsi` 為 `null`）；`lat`、`lon` 可能為 `null`（站台未列於座標設定時）。

`from`、`to` 為含時區的 ISO 8601 時間，兩端皆含。`stage` 可為 `normalize`、`dedupe_validate`、`enrich_correlate`、`serve`；省略時依序執行這四個階段，指定單一階段時，回應的 `stale_stages` 列出之後必須接著重跑的階段。

列舉值：

- `operator_role`：`duty_operator`（值班操作員）、`data_engineer`（資料工程師）、`system_admin`（系統管理員）。
- `correlation_status`：`matched`（已關聯到 AIS）、`unmatched`（未關聯）。
- 處置的 `status`：`confirmed`、`false_positive`、`monitoring`；`expected_status` 另可為 `pending`。

`POST /api/pipeline/run` 與處置請求含未定義的欄位時回 422 `invalid_request`。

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

已知限制：`data_version` 不分批次，執行無關批次的管線也會要求重新載入。單一快照收錄全部關聯，大小仍隨關聯筆數成長。

### 服務限制與逾時

- 上傳：上限 50 MiB，每個 `api` 行程同時只接收一個；讀完上傳內容的期限 60 秒。經 `web` 時，nginx 先收完整個內容才轉給 `api`，這 60 秒只涵蓋 nginx 到 `api` 的傳送；直接連 `api`（或經前端開發伺服器）時則涵蓋呼叫端的整個上傳。
- 資料庫連線：每個 `api` 行程至多同時使用 20 個請求連線，超出的請求排隊等待。
- PostgreSQL：API 請求的語句期限 30 秒、鎖等待期限 10 秒；匯入與管線執行不限語句時間，鎖等待期限仍適用。建立連線期限 5 秒（資料庫網址或 `PG*` 環境變數有指定時以指定值為準）。SQLite 沒有語句期限，鎖等待 5 秒。
- `web`：連到 `api` 的期限 5 秒，等待回應的期限 300 秒。超過 300 秒時回 504 `upstream_timeout`，但管線可能仍在執行並完成；重跑前先查看執行紀錄（資料管線頁或 `GET /api/pipeline/runs`）。尚未結束的階段不會出現在紀錄中，因此執行中的紀錄也可能顯示為成功；完整執行須看到 `serve` 才算完成。仍在執行時再送出會回 409 `pipeline_busy`。

上傳的大小上限與期限、連線數上限，以及 PostgreSQL 的語句與鎖等待期限，設定於 [apps/api/config/service.toml](apps/api/config/service.toml)。

### 錯誤格式

```json
{"error": {"code": "pipeline_busy", "message": "另一個管線正在執行中，請稍後再試"}}
```

| HTTP 狀態 | `code` |
|---|---|
| 400 | `host_not_allowed`（見[網路開放範圍](#網路開放範圍)）、`upload_incomplete`（上傳途中連線中斷，批次未匯入；通常只在不經 `web`、直接連 `api` 時發生，呼叫端多半收不到此回應） |
| 404 | `not_found`、`batch_not_found`、`vessel_not_found`、`event_not_found` |
| 405 | `method_not_allowed` |
| 408 | `upload_timeout` |
| 409 | `pipeline_busy`、`stage_prerequisite`、`event_status_conflict`、`event_not_current` |
| 413 | `payload_too_large` |
| 415 | `unsupported_media_type` |
| 422 | `invalid_request`、`invalid_batch` |
| 500 | `pipeline_failed`、`ground_truth_invalid`、`internal_error` |
| 502、503、504 | `upstream_unavailable`、`database_unavailable`、`upstream_timeout` |
| 其他 HTTP 錯誤 | `http_error` |

`GET /api/evaluation/report` 在下列情況回 409 `stage_prerequisite`：該批次的管線階段尚未全部成功或已過期；持有該批次部分內容的其他批次有同樣情形；或持有非 `online` 心跳的批次缺少現行站台關聯（見[升級既有資料庫](#升級既有資料庫)）。503 `database_unavailable` 除了無法連線資料庫，也可能是資料庫忙碌：SQLite 鎖等待逾時，或 PostgreSQL 的鎖等待、語句逾時，稍後重送即可（重複上傳與重跑不會產生重複紀錄）。管線各階段分別提交，`POST /api/pipeline/run` 回 503 時較早的階段可能已經寫入。

同一時間只允許一個管線執行，匯入也算在內；此時另外送出的匯入與管線執行請求會收到 409 `pipeline_busy`，稍後重送即可，查詢類請求不會因此被拒。另一個批次仍在上傳或匯入中時，新的匯入請求同樣回 409 `pipeline_busy`。使用 SQLite 時這個鎖只在單一行程內有效（例如命令列與 API 同時執行時不會互相回報忙碌）。管線在請求內同步執行，回應時即已完成。

## 工作台

全部頁面都標示「合成資料」。

- **態勢總覽**（`#/overview`，首頁）：監測船舶數、待確認事件、感測站健康與資料品質分數等指標卡、事件趨勢圖，以及待處理事件的快速跳轉。
- **態勢地圖**：船舶最新位置、選取船舶的軌跡、RF 偵測點、事件與 `dark_target` 不確定範圍圈，可開關圖層，並可從地圖處置事件。地圖只載入最新的 500 筆 RF 偵測與最新的 1000 筆事件；尚未完成關聯的偵測顯示為「尚未關聯」。座標完全相同的事件（例如同一站台的多次異常）圖示會環狀散開。船舶依 MMSI 排序至多顯示 5000 艘，單一航跡至多最新 5000 點，超出時畫面會註明。（`#/map`）
- **事件清單**：依類型與狀態篩選；展開後可看判定依據、證據鏈（關聯紀錄與原始訊息）、信心值組成（僅比對到 AIS 的 RF-AIS 關聯有）、AIS 軌跡片段（`dark_target` 與 `station_degraded` 事件沒有）與稽核軌跡（含處置當下的證據快照與是否已變更）。（`#/events`）
- **資料管線**（`#/pipeline`）：批次清單、各階段筆數與耗時、品質報告對帳結果、`quarantine` 隔離資料檢視，以及單階段重跑。可手動重新載入；品質報告、隔離資料與執行紀錄載入失敗時可分別重試。
- **系統狀態**（`#/system`）：感測站心跳與時鐘偏移、模型版本與推論統計，以及合成資料的評估報告（precision／recall）。
- **示範角色**：頁首可切換值班操作員、資料工程師、系統管理員。角色只會記錄在稽核紀錄中，不是權限控管；系統沒有帳號與登入，請勿對外公開服務。預設只接受本機連線，開放區網前請先閱讀[網路開放範圍](#網路開放範圍)的警告。

頁面顯示發生錯誤時，頁首導覽仍可使用，可重試或改看其他頁面。

地圖底圖的圖磚取自 OpenStreetMap，需要瀏覽器能連上網際網路；圖磚無法載入時改顯示經緯度格線。

### 處置與稽核

- 事件初始狀態為待確認（`pending`），可處置為已確認（`confirmed`）、誤報（`false_positive`）或持續觀察（`monitoring`）；新狀態不可與目前狀態相同。
- 請求須附上操作員看到的 `expected_status`；若事件狀態已變更（可能是他人處置，或自己先前結果不明的送出其實已寫入），回 409 且不寫入。
- 已失效（非現行）的事件不可處置。
- 每次處置與狀態變更在同一交易寫入稽核表，稽核紀錄只能新增，不可修改或刪除。備註上限 1000 字。
- 管線重跑後，事件狀態與稽核紀錄保留。
- 每筆處置在同一交易保存寫入當下的事件證據快照（事件欄位、判定依據、全部關聯紀錄、相關紀錄的時間與座標、軌跡片段）。事件明細將快照與現行證據比對，回傳 `evidence_changed`；工作台顯示「處置後證據已變更」或「證據未變更」，並可展開快照。
- 加入快照功能之前寫入的處置沒有快照（`evidence_json` 與 `evidence_changed` 為 `null`），也不事後回填。快照格式版本無法辨識時，`evidence_changed` 同樣為 `null`。
- 已知限制：從開啟明細到送出處置之間若管線重跑，系統不會偵測。送出時只檢查事件仍為現行且狀態等於 `expected_status`，快照保存的是寫入當下的證據，未必是操作員看到的內容。
- 送出處置後若收到 502、504、500 `internal_error`、無法解讀的回應或連線中斷，**結果不明**：處置可能已經寫入。工作台會重新載入，並在處置表單顯示訊息（沒有表單可接收時，例如已切換事件或頁面，改以通知顯示）；請先查看稽核軌跡，再決定是否重送。

## 指標定義（API）

- **感測站健康**：取每站最新的心跳。逾時指該心跳比所有站點中最新的心跳早超過 300 秒（以資料時間為基準，不看系統時鐘；門檻為經驗值，見 [apps/api/config/service.toml](apps/api/config/service.toml)）。
  - `offline`：回報 `offline` 或已逾時。
  - `degraded`：未逾時且回報 `degraded`。
  - `healthy`：其餘情況。
- **資料品質分數**：`valid ÷（valid + quarantined）`，以資料庫中所有批次的相異訊息計算，重複上傳不影響分數；沒有任何訊息時為 `null`。規格未定義此分數，此為本專案的約定。
- **事件趨勢**：以最新資料時間所在的小時為最後一桶，往前共 24 個小時桶。

## 使用限制

- `received_at` 取自批次檔並直接信任；`future_timestamp` 以它為基準，批次檔的接收時間錯誤時，判定也會跟著錯。
- 時鐘校正只使用同一批次的心跳。重複心跳的判定以保留筆的接收時間為準；若另一批次已匯入同一心跳但尚未執行到 `dedupe_validate`，本批次只能依自身最早收件判定，之後結論不同時需重跑本批次。
- RF-AIS 關聯與 AIS 空窗偵測以單一批次檔為範圍，一個檔案應涵蓋一段完整的觀測期間。
- 模擬器的各個種子共用相同的 MMSI 與日期；為了讓地圖可讀，一個資料庫只匯入一個種子。
- `station_degraded` 只依心跳回報的狀態判定。站台停止回報時，只有靜默前的異常心跳不足門檻筆數（含完全沒有異常心跳）才不會產生事件；已達門檻時仍會提出事件，但事件止於最後一筆異常心跳，不含之後的靜默時間。
- 站台異常期間以單一批次的內容計算（含與其他批次重複、由其他批次持有的心跳）。內容不重疊的批次檔彼此不合併，任一批次內不足門檻筆數時該批次不提出事件。內容重疊的後到批次會讀到重疊部分，但先前批次的事件不更新，同一次中斷可能在每個批次各有一個事件。
- 上述情況會讓內容重疊批次的評估報告低估 precision 或 recall：對帳檔只有一次中斷，評分卻可能計入兩個事件，多出者算誤報；若兩個事件各自的時間重疊都不足，還會算漏報。
- 跨批次延續時，事件的起始時間與持續時間自本批次的第一筆異常心跳起算，異常心跳數等筆數則涵蓋本批次可見的整段期間。
- 感測站座標是合成的設定值，不代表任何真實地點；未列於設定的站台，其事件出現在事件清單但不會畫在地圖上。
- 主機 CPU 超過約 150 個時，`web` 的 nginx 依 CPU 數啟動的 worker 可能超出 256 MiB 記憶體上限（推估值，未實測）。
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

### 尚未偵測的情況

- 停止回報前的異常心跳不足門檻筆數（含完全沒有）的站台靜默。
- 跨越兩個內容不重疊批次檔的 AIS 空窗或候選事件。
- 批次結束時仍未恢復的 AIS 空窗。
- 落在某艘船關聯距離門檻內（且時間窗內有該船 AIS）的無 AIS 目標：偵測會關聯到該船。

### RF-AIS 關聯規則

- AIS 定位在時間窗（±120 秒）內，依航速、航向推算到偵測時刻後，距偵測點不超過關聯距離門檻（150 公尺加 1.5 倍定位不確定度）的船舶才是候選。
- 同一艘船有多筆符合時，取空間分數與時間分數加權（權重 0.40 與 0.15）最高的一筆，不只看距離；同分時依序取時間差、距離較小者。信心值以該筆計算，多艘候選取信心值最高者。
- 指紋歷史由同指紋的其他偵測投票（各投給距離最近的候選船，不含自己）。只有得票最多的船唯一、總票數至少 2 且其占比至少 0.5，才視為指紋指向該船；同票時不指向任何船。信心值的指紋分數仍依各船得票占比計算。
- 已知限制：沒有指紋的偵測，距離門檻內有多艘船時只能依距離與時間判定，可能關聯到錯誤的船。

以上數值在 [apps/api/config/pipeline.toml](apps/api/config/pipeline.toml) 的 `[correlation]`。權重、中性分數、占比與信心門檻須介於 0 與 1（權重合計 1，中等級門檻不高於高等級門檻），否則無法載入設定。

### `implausible_jump` 判定規則

同一 MMSI 相鄰兩筆定位的推估航速超過船型上限的 3 倍，即為跳變。兩筆時間相同時算不出航速，相距超過 `same_time_tolerance_m`（500 公尺，經驗值）同樣視為跳變，事件沒有推估航速。跳變後 1 小時內回到原軌跡不另計一次。`same_time_tolerance_m` 與倍率 `jump_speed_factor` 在 [apps/api/config/pipeline.toml](apps/api/config/pipeline.toml) 的 `[enrichment]`。

### `station_degraded` 判定規則

同一站台連續至少 3 筆非 `online` 的心跳即提出一個候選事件。`online` 心跳結束該段期間；相鄰兩筆心跳相隔超過 300 秒也視為中斷，不併為同一段。事件起訖為本批次持有的第一筆異常心跳到收尾心跳（恢復的 `online` 心跳；沒有時為最後一筆異常心跳）。筆數門檻 `station_min_heartbeats` 與間隔門檻 `heartbeat_silence_s` 皆為經驗值，感測站的合成座標（`events.station_positions`）也在同一個檔案 [apps/api/config/pipeline.toml](apps/api/config/pipeline.toml)。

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

兩個門檻皆為經驗值，在 [apps/api/config/pipeline.toml](apps/api/config/pipeline.toml) 的 `[validation]`。

時鐘校正的已知限制：

- 偏移在兩筆心跳之間才開始時，下一筆心跳之前的訊息仍沿用前一筆的偏移量，新的偏移沒有被校正。
- 站台時鐘重設（往回撥）後，回報時間與重設前重疊，訊息可能套用重設前的舊心跳。
- 第一筆有效心跳之前（依回報時間）的訊息沒有可用的校正量，事件時間保留站台時鐘的誤差，時鐘慢的站台同樣如此。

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

### 無 AIS 目標的放置類別

每個種子注入 7 個無 AIS 目標：

| 類別 | 數量 | 放置方式 |
|---|---|---|
| `remote` | 4 | 遠離船舶活動海域 |
| `lane` | 2 | 在船舶活動海域內小幅漂移 |
| `near_vessel` | 1 | 每次偵測都在某艘船真實位置旁 500–2000 公尺的固定位移處 |

`python -m eval.run` 的報告另列各類別的 recall（以偵測筆數計），僅供參考，不影響通過判定；評估 API 與系統狀態頁沒有這項分列。

### 量測結果（合成資料）

`python -m eval.run` 的結果為通過。模型 `rule-baseline 1.0+0423ba5a`（特徵版本 `rf-features-2`），種子 505、101、202、303、404，門檻 precision ≥ 0.8、recall ≥ 0.8、`ais_gap` 與 `station_degraded` 時間重疊 ≥ 0.5。模擬器版本以種子 42 原始批次的 SHA-256 識別（`454c3aca1e92baf73a5924c9d061e560c617322b9512360e7f5a8228b37baa9e`，由 [apps/simulator/tests/test_simulator.py](apps/simulator/tests/test_simulator.py) 固定）。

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

## 持續整合

[.github/workflows/ci.yml](.github/workflows/ci.yml) 在推送到 `main` 與 pull request 時執行（資料皆為合成資料）：

- `backend`：分三個分片平行執行 `pytest`，每個分片都帶 PostgreSQL 服務，工作上限 6 分鐘。
  - `core`：排除另外兩個分片後的所有測試。
  - `reconcile`：`apps/api/tests/test_reconcile.py`。
  - `simulator-eval`：`apps/simulator` 與 `eval` 的測試，並執行 `python -m eval.run` 多種子關卡。
- `frontend`：型別檢查、測試與建置。
- `images`：在 3 分鐘上限內執行 `docker compose up --build --detach`，經 `web` 的 port 等到示範資料的事件出現，確認該批次對帳結果為 `matched` 且首頁可開啟，`demo-data` 以非零代碼結束時立即失敗；接著以 [.github/scripts/check-network-boundary.sh](.github/scripts/check-network-boundary.sh)（上限 2 分鐘）檢查同一套系統：只有 `web` 發布埠且僅在 `127.0.0.1`、`web` 與 `api` 拒絕不認得的 Host、安全標頭、請求大小上限，以及 `web` 拒絕不合法的 `EXTRA_ALLOWED_HOSTS`；同時檢查各容器設有記憶體與行程數上限、移除全部 capability 且未加回、非特權模式、啟用 `no-new-privileges`，以及 `web` 在處理請求時解析 `api`。之後執行 `docker compose build`。失敗時印出 Compose 日誌。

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

API 的互動式文件在 <http://127.0.0.1:8000/docs>（介面資源由外部 CDN 載入，需要能連上網際網路）。以 Docker 啟動時 `api` 不發布埠，`web` 也不代理此路徑。

## 不使用 Docker 執行測試

需要 [uv](https://docs.astral.sh/uv/)（Python 3.12）與 Node.js（`^20.19.0`、`^22.13.0` 或 `>=24`；容器與 CI 使用 24）。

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
