# 已知限制、持續整合與第三方授權

← 返回 [README](../README.md)

## 已知限制

評估分數的限制緊鄰量測結果，見[結果的解讀限制](pipeline-and-evaluation.md#結果的解讀限制)。

### 安全與部署

- 系統仍沒有帳號與登入驗證；但 AIS 模式切換、M7 工作流與統一稽核遮罩已由 `X-Actor-Role` 標頭執行輕量 RBAC 檢查（缺漏、無效或越權回 403 `permission_denied`；統一稽核查詢省略標頭時 fail-closed 預設為最嚴格遮罩 `viewer`）。由於標頭由呼叫端自帶，並非真正的身分驗證，仍不可對外公開服務。事件處置的示範角色（`operator_role`）則獨立於此機制，只記錄在稽核紀錄中。開放到本機以外前請先閱讀[網路開放範圍](installation-and-operations.md#網路開放範圍)的警告。
- 資料庫帳號分離只阻止改寫既有的 6 張受保護 append-only 資料表（`raw_messages`、`event_dispositions`、`track_lineage_events`、`fusion_inference_records`、`workflow_audit_log`、`ais_mode_audit_log`），不阻止偽造的新增，且防不了知道管理密碼的人（見[資料庫帳號](installation-and-operations.md#資料庫帳號)）。
- 主機 CPU 超過約 150 個時，`web` 的 nginx 依 CPU 數啟動的 worker 行程與暫存檔仍可能逼近 512 MiB 記憶體上限（推估值，未實測；該上限同時涵蓋 `tmpfs` 上傳緩衝空間）。

### 管線與執行

- 管線在請求內同步執行，沒有佇列或背景工作；同一資料庫同一時間只執行一個管線（匯入也算在內），長時間執行受[服務限制與逾時](api-reference.md#服務限制與逾時)的期限影響。
- 使用 SQLite 時，管線鎖只在單一行程內有效（例如命令列與 API 同時執行時不會互相回報忙碌）。
- `data_version` 不分批次，執行無關批次的管線也會要求重新載入事件明細。單一證據快照收錄全部關聯，大小仍隨關聯筆數成長。
- 從開啟明細到送出處置之間若管線重跑，系統不會偵測。送出時只檢查事件仍為現行且狀態等於 `expected_status`，快照保存的是寫入當下的證據，未必是操作員看到的內容。
- 證據快照不保存同時刻跳變的距離門檻（`same_time_tolerance_m`），只有門檻改變時不會顯示「處置後證據已變更」。此門檻在 `enrich_correlate` 用於判定、由 `serve` 記錄，調整設定後兩個階段都須重跑。
- 關聯過期檢查（`stale_rf_owner`）只偵測「缺少現行關聯」與「關聯到已被移出的 AIS 定位」。**若某筆 AIS 定位在之後的重跑才變成有效或改變了事件時間**，不會觸發這項檢查；而且最終結果取決於各批次執行 `serve` 的先後順序。調整設定後必須**依落地順序（由舊到新）**重跑各批次，否則較晚的批次可能因較早的持有批次之後才移出定位，而再次符合「關聯到已移出定位」的條件並被標記為過期。
- 推論紀錄和 `pipeline_runs` 一樣是執行紀錄：每次成功的 `serve` 依[規格](spec/05-correlation-events-ml.md)為每次推論（本批次持有的每筆 RF 偵測各一次）新增一筆，事件與其他資料重跑仍不產生重複。
  - 紀錄不會清除，筆數隨每次重跑增加。
  - `serve` 失敗時，該次的推論紀錄一併回滾。
  - 升級前特徵未改變的重跑沒有留下紀錄，升級後也不回填。

### 資料與時間

- `received_at` 取自批次檔並直接信任；`future_timestamp` 以它為基準，批次檔的接收時間錯誤時，判定也會跟著錯。
- 時鐘校正只使用同一批次的心跳。重複心跳的判定以保留筆的接收時間為準；若另一批次已匯入同一心跳但尚未執行到 `dedupe_validate`，本批次只能依自身最早收件判定，之後結論不同時需重跑本批次。
- 偏移在兩筆心跳之間才開始時，下一筆心跳之前的訊息仍沿用前一筆的偏移量，新的偏移沒有被校正。模擬器注入的偏移恰從心跳時刻開始，示範資料不會遇到這個情況。
- 站台時鐘重設（往回撥）後，回報時間與重設前重疊，訊息可能套用重設前的舊心跳。
- 第一筆有效心跳之前（依回報時間）的訊息沒有可用的校正量，事件時間保留站台時鐘的誤差，時鐘慢的站台同樣如此。
- RF-AIS 關聯與 AIS 空窗偵測以單一批次檔為範圍，一個檔案應涵蓋一段完整的觀測期間。
- 模擬器的各個種子共用相同的 MMSI 與日期；為了讓地圖可讀，一個資料庫只匯入一個種子。

### 關聯與事件

- 沒有指紋的偵測，距離門檻內有多艘船時只能依距離與時間判定，可能關聯到錯誤的船。
- 指紋歷史以本次計算範圍內同指紋的其他所有偵測投票，包含時間較晚者。先前偵測的關聯、信心值與事件佐證因此會受之後的資料影響；這是對整批資料的事後分析，不能代表即時處理的表現。
- M1–M4 管線分類器仍是規則式基線（`rule-baseline`），沒有訓練模型；類別與機率僅供參考。`dark_target` 是否成立由規則決定，分類器只提供信心值。另 M6 融合評估模組（`apps/api/fusion/models.py`、`POST /api/fusion/evaluate`）提供可訓練之 L2 邏輯迴歸基準 `logistic_baseline`，僅供合成資料無洩漏基準對照。
- `station_degraded` 只依心跳回報的狀態判定。站台停止回報時，只有靜默前的異常心跳不足門檻筆數（含完全沒有異常心跳）才不會產生事件；已達門檻時仍會提出事件，但事件止於最後一筆異常心跳，不含之後的靜默時間。
- 站台異常期間以單一批次的內容計算（含與其他批次重複、由其他批次持有的心跳）。內容不重疊的批次檔彼此不合併，任一批次內不足門檻筆數時該批次不提出事件。內容重疊的後到批次會讀到重疊部分，但先前批次的事件不更新，同一次中斷可能在每個批次各有一個事件。
- 上述情況會讓內容重疊批次的評估報告低估 precision 或 recall：對帳檔只有一次中斷，評分卻可能計入兩個事件，多出者算誤報；若兩個事件各自的時間重疊都不足，還會算漏報。
- 跨批次延續時，事件的起始時間與持續時間自本批次的第一筆異常心跳起算，異常心跳數等筆數則涵蓋本批次可見的整段期間。
- 感測站座標是合成的設定值，不代表任何真實地點；未列於設定的站台，其事件出現在事件清單但不會畫在地圖上。
- 頁面與 `GET /api/evaluation/report` 的評估只涵蓋一個批次；是否通過多種子門檻以 `python -m eval.run` 為準。

### 尚未偵測的情況

- 停止回報前的異常心跳不足門檻筆數（含完全沒有）的站台靜默。
- 跨越兩個內容不重疊批次檔的 AIS 空窗或候選事件。
- 批次結束時仍未恢復的 AIS 空窗。
- 落在某艘船關聯距離門檻內（且時間窗內有該船 AIS）的無 AIS 目標：偵測會關聯到該船。

### 工作台顯示上限

- 地圖只載入最新的 500 筆 RF 偵測與最新的 1000 筆事件。
- 船舶依 MMSI 排序至多顯示 5000 艘，單一軌跡至多最新 5000 點，超出時畫面會註明。
- 系統狀態頁的評估批次選單只載入最新的 200 個批次；更舊批次的評估以 `GET /api/evaluation/report?batch_id=<批次代號>` 查詢。
- 資料管線頁的執行紀錄只列每個批次最新的 10 次執行，其餘以 `GET /api/pipeline/runs` 查詢；隔離區資料檢視採分頁顯示，每頁 50 筆（`QuarantineSection.tsx`）。
- 航跡本體頁（`#/tracks`）載入的航跡與關聯清單 API（`GET /api/ontology/tracks`、`GET /api/ontology/associations`）預設上限為 200 筆（單頁最高 1000 筆）；本體輻射源與資產清單 API（`GET /api/ontology/emitters`、`GET /api/ontology/assets`）同為預設 200 筆、單頁最高 1000 筆。單一航跡明細（`GET /api/ontology/tracks/{track_id}`）回傳該航跡之完整偵測、關聯事件、關聯建議與系譜紀錄（無筆數上限）；`GET /api/detections` 預設上限則為 500 筆（最高 5000 筆）。
- 工作流與方案頁（`#/workflow`）的案件與稽核清單 API 預設上限為 100 筆（單頁最高 1000 筆）。
- 態勢總覽的待處理事件至多列 10 筆，完整清單見事件清單頁。

## 持續整合

[.github/workflows/ci.yml](../.github/workflows/ci.yml) 在推送到 `main` 與 pull request 時執行（資料皆為合成資料）。CI 與 `apps/api/Dockerfile` 皆使用 `uv ... --locked`（確保 `uv.lock` 與 `pyproject.toml` 一致）；本機範例則多使用 `--frozen`。

- `backend`：分四個分片平行執行 `uv run --locked pytest`，每個分片都帶 PostgreSQL 服務，工作上限 6 分鐘。
  - `core`：排除另外三個分片後的所有測試。
  - `pipeline-ontology`：`apps/api/tests/test_pipeline_cli.py`、`apps/api/tests/test_ontology_tracks.py`、`apps/api/tests/test_api_workflow.py`、`apps/api/tests/test_enrich_correlate.py`。
  - `reconcile`：`apps/api/tests/test_reconcile.py`。
  - `simulator-eval`：`apps/simulator` 與 `eval` 的測試，並以 `uv run --locked python -m eval.run` 執行多種子關卡。
- `typing`：以 `uv run --locked --group typing mypy` 對後端、模擬器與評估腳本做嚴格型別檢查（不含測試碼），工作上限 5 分鐘。
- `frontend`：依序執行 `npm ci`、`npm run lint`（`oxlint`）、`npm run typecheck`、`npm test` 與 `npm run build`，工作上限 6 分鐘。
- `pins`：執行 [check-pinned-versions.sh](../.github/scripts/check-pinned-versions.sh)，檢查映像 `@sha256` digest、action 40 碼 SHA 與版本註解、`postgres` 引用、`uv==` 版本與 Node／Python 版本在各處一致，工作上限 2 分鐘。
- `images`：啟動完整系統後依序檢查，工作上限 17 分鐘；失敗時印出 Compose 日誌。
  1. `docker compose up --build --detach`，經 `web` 的 port 等到示範資料的事件與 `serve` 成功紀錄出現，確認該批次對帳結果為 `matched`、評估報告在 PostgreSQL 上 `status == "available"` 且四類事件全部通過且 `untraceable_events == 0`，以及首頁含 `id="root"`，`demo-data` 以非零代碼結束時立即失敗（步驟上限 3 分鐘，含建置）。
  2. [check-network-boundary.sh](../.github/scripts/check-network-boundary.sh)（上限 2 分鐘）：只有 `web` 發布埠且僅在 `127.0.0.1`、`api` 允許連上顯式定義的 `*_egress` 網路（供前端切至真實 AIS 模式時連線外部 API），其餘後端服務與網路維持 `internal: true`、`web` 與 `db` 不共用網路且 `web` 無法解析 `db`、所有容器啟用 `read_only: true` 且設有記憶體與行程數上限、移除全部 capability 且未加回、非特權模式、啟用 `no-new-privileges`；驗證 nginx 4 處代理 location（含 `/api/ws/events` WebSocket 代理之 HTTP/1.1 與 `Upgrade`／`Connection`／`Host` 標頭設定）、`/healthz` 回 200、`/readyz`／`/docs`／缺少的靜態檔回 404、`bad_request`／`uri_too_long` 回統一 JSON；`web` 與 `api` 拒絕不認得的 Host、安全標頭、請求大小上限、`web` 拒絕不合法的 `EXTRA_ALLOWED_HOSTS`，並在處理請求時解析 `api`（含 `ndots:1`）。
  3. [check-database-privileges.sh](../.github/scripts/check-database-privileges.sh)（上限 2 分鐘）：`api` 與 `demo-data` 未持有管理帳號的帳密，且從 `api` 容器實際嘗試改寫全部 6 張受保護 append-only 資料表（`raw_messages`、`event_dispositions`、`track_lineage_events`、`fusion_inference_records`、`workflow_audit_log`、`ais_mode_audit_log`）、停用 trigger、切換角色、建立資料表等操作，全部須以權限不足（`SQLSTATE 42501`）被拒絕。
  4. 在容器內以執行期角色對測試資料庫執行 `test_db.py` 與 `test_api_dispositions.py`（上限 2 分鐘）。
  5. 在容器內產生種子 `7` 的合成資料並確認檔案存在，另執行 `python -m eval.run --seeds 505`（上限 3 分鐘）。
  6. `docker compose build`（上限 3 分鐘）。

### 固定版本的更新

Docker 基底映像以「版本標籤加 digest」固定，GitHub Actions 固定到 commit SHA（行尾註明版本）。專案透過 [.github/dependabot.yml](../.github/dependabot.yml) 每月自動建立更新 PR（將 `minor` 與 `patch` 群組化，含 7 天 `cooldown` 避開剛發布版本，為經驗值；未被忽略的主版本更新仍可能各自開出獨立 PR），涵蓋五個 ecosystem：

- `github-actions`（`/`）
- `docker`（`/apps/api`、`/apps/web`）：忽略 `python` 主／次版本（受 `requires-python <3.13` 限制）、`node` 主版本（未必為 LTS，且需人工評估與 CI 同步），以及 `nginxinc/nginx-unprivileged` 次版本（偶數為 stable、奇數為 mainline）。
- `docker-compose`（`/`）：忽略 `postgres` 主版本（避免資料目錄格式不相容）。
- `uv`（`/`）
- `npm`（`/apps/web`）

下列項目不在 Dependabot 更新範圍，仍須手動處理：

- **`uv==` 版本**：寫在 [apps/api/Dockerfile](../apps/api/Dockerfile) 與 [.github/workflows/ci.yml](../.github/workflows/ci.yml)，須同步更新為同一版。
- **CI 的 `postgres` 引用**：`docker-compose.yml` 與 `.github/workflows/ci.yml` 的 `postgres` 映像標籤與 `@sha256` digest 必須完全相同，測試用的資料庫才與實際執行一致。Dependabot 會更新 `docker-compose.yml` 的 `postgres`（`minor`／`patch` 未忽略）而不會同步更新 `.github/workflows/ci.yml`，因此該 PR 會讓 `pins` 工作失敗，直到手動同步 `.github/workflows/ci.yml` 為止。
- **跨檔案的 Node／Python 版本**：`pins` 工作會比對 Dockerfile 與 `.github/workflows/ci.yml` 的 Node **主版本**與 Python **次版本**是否一致（Dependabot 已忽略 Node 主版本與 Python 主／次版本）。若手動或經其他 PR 只修改其中一邊，須將兩邊對齊才能通過 `pins`。
- **API 契約再生**：修改後端 schema 或 FastAPI 路由後，須依序重新產生 [apps/api/openapi.json](../apps/api/openapi.json) 與前端 API 型別並一併提交：
  ```bash
  PYTHONPATH=.:apps uv run --frozen python -m api.openapi_export
  npm --prefix apps/web run generate:api
  ```
- 若需手動查詢其他版本：Docker 映像可用 `docker buildx imagetools inspect <映像>:<標籤>` 查出新的 digest（標籤與 digest 一起更新）；Action 可用 `git ls-remote https://github.com/<擁有者>/<名稱> 'refs/tags/<版本>*'` 查出 commit SHA（附註標籤取 `^{}` 那一列，SHA 與行尾版本一起更新）。

Python 與 npm 相依分別由 `uv.lock` 與 `apps/web/package-lock.json` 鎖定。

## 第三方授權

| 項目 | 授權或條款 |
|---|---|
| OpenStreetMap 地圖資料（工作台預設底圖與 README 的畫面） | [Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/)；標示方式見 [OpenStreetMap 版權頁](https://www.openstreetmap.org/copyright) |
| OpenStreetMap 圖磚服務（預設底圖來源） | 另有[圖磚使用政策](https://operations.osmfoundation.org/policies/tiles/)（須標示來源、不得大量下載、不保證可用性）；[改用其他來源](installation-and-operations.md#更換地圖底圖)時依該提供者的條款 |
| `psycopg`、`psycopg-binary` | [LGPL-3.0-only](https://spdx.org/licenses/LGPL-3.0-only.html)（[psycopg](https://pypi.org/project/psycopg/)、[psycopg-binary](https://pypi.org/project/psycopg-binary/)） |
| Leaflet | [BSD-2-Clause](https://github.com/Leaflet/Leaflet/blob/v1.9.4/LICENSE) |
| Tailwind CSS | [MIT](https://github.com/tailwindlabs/tailwindcss/blob/main/LICENSE) |
| visx (`@visx/*`) | [MIT](https://github.com/airbnb/visx/blob/master/LICENSE) |

上表只列主要項目；完整相依見 [uv.lock](../uv.lock) 與 [apps/web/package-lock.json](../apps/web/package-lock.json)，各依其授權。
