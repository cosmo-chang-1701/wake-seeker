# REST API 與處置規格

← 返回 [README](../README.md)

## REST API

路徑以 `/api` 開頭者以及 `/healthz` 由 `web` 服務反向代理到後端。回應為 JSON。完整機器可讀契約見 [apps/api/openapi.json](../apps/api/openapi.json)。標示「擴充」的九個端點不在 [docs/spec/06-rest-api.md](spec/06-rest-api.md) 的清單中。

| 方法與路徑 | 說明 | 參數 |
|---|---|---|
| `GET /healthz` | 存活檢查（經 `web` 代理，僅檢查行程存活，不查資料庫） | |
| `GET /readyz`（擴充） | 就緒檢查（僅在 `api` 服務上，`web` 不代理，回 404）；開新連線執行 `SELECT 1`（單一探測名額序列化，語句與鎖等待期限 2 秒、連線期限 5 秒），失敗回 503 `database_unavailable` | |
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
| `GET /api/models` | 模型版本與推論統計（欄位定義見[指標定義](#指標定義api)） | |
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

下表列出 `api.errors.ERROR_CATALOG` 的全部錯誤代碼，以及僅由 `web`（nginx）反向代理層產生的四個代碼（標示「僅 nginx」）。`host_not_allowed`、`payload_too_large`、`internal_error` 在請求尚未送到 `api` 時也可能由 nginx 以相同 JSON 格式直接回應。

| HTTP 狀態 | `code` | 來源／說明 |
|---|---|---|
| 400 | `host_not_allowed` | Host 不在允許清單（見[網路開放範圍](installation-and-operations.md#網路開放範圍)）；`api` 與 nginx 都會檢查 |
| 400 | `upload_incomplete` | 上傳途中連線中斷，批次未匯入（通常只在不經 `web`、直接連 `api` 時發生，呼叫端多半收不到此回應） |
| 400 | `bad_request` | 僅 nginx：解析 Host 前的請求格式錯誤，或標頭過大（nginx 內部 494 轉為 400） |
| 404 | `not_found` | 找不到指定的路徑或資源 |
| 404 | `batch_not_found` | 找不到指定的批次 |
| 404 | `vessel_not_found` | 找不到此船舶的定位資料 |
| 404 | `event_not_found` | 找不到指定的事件 |
| 404 | `disposition_not_found` | 找不到指定的處置紀錄，或該紀錄不屬於指定的事件 |
| 405 | `method_not_allowed` | 此路徑不支援所用的 HTTP 方法 |
| 408 | `upload_timeout` | 上傳逾時，請重新上傳 |
| 409 | `pipeline_busy` | 另一個批次或管線作業正在執行中 |
| 409 | `stage_prerequisite` | 管線階段前置條件尚未滿足、結果已過期，或相關資料須先重跑 |
| 409 | `event_status_conflict` | 事件狀態已被更新，請重新整理後再處置 |
| 409 | `event_not_current` | 此事件已不是現行事件，無法處置 |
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

- 事件初始狀態為待確認（`pending`），可處置為已確認（`confirmed`）、誤報（`false_positive`）或持續觀察（`monitoring`）；新狀態不可與目前狀態相同。
- 請求須附上操作員看到的 `expected_status`；若事件狀態已變更（可能是他人處置，或自己先前結果不明的送出其實已寫入），回 409 且不寫入。
- 已失效（非現行）的事件不可處置。
- 每次處置與狀態變更在同一交易寫入稽核表，稽核紀錄只能新增，不可修改或刪除。備註上限 1000 字。
- 管線重跑後，事件狀態與稽核紀錄保留。
- 每筆處置在同一交易保存寫入當下的事件證據快照（事件欄位、判定依據、全部關聯紀錄、相關紀錄的時間與座標、軌跡片段）。事件明細將快照與現行證據比對，回傳 `evidence_changed`；工作台顯示「處置後證據已變更」或「證據未變更」，並可展開快照。
- 加入快照功能之前寫入的處置沒有快照（`evidence_json` 與 `evidence_changed` 為 `null`），也不事後回填。快照格式版本無法辨識時，`evidence_changed` 同樣為 `null`。
- 從開啟明細到送出處置之間的管線重跑不會被偵測，見[已知限制](limitations-and-ci.md#管線與執行)。
- 送出處置後若收到 502、504、500 `internal_error`、無法解讀的回應或連線中斷，**結果不明**：處置可能已經寫入。工作台會重新載入，並在處置表單顯示訊息（沒有表單可接收時，例如已切換事件或頁面，改以通知顯示）；請先查看稽核軌跡，再決定是否重送。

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
