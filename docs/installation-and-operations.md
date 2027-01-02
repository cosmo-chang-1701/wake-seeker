# 安裝、部署與維運指南

← 返回 [README](../README.md)

## 啟動設定與環境變數

啟動後開啟 <http://localhost:8080>，首頁為態勢總覽；示範用合成資料的載入方式見[啟動時自動載入的示範資料](#啟動時自動載入的示範資料)。如需改用其他 port，可設定 `WEB_PORT`：

```bash
WEB_PORT=9090 docker compose up --build
```

也可將 `.env.example` 複製為 `.env` 後修改其中的值。

### AIS 資料來源環境變數（選用）

資料模式已移除 `AIS_MODE` 環境變數，改由前端切換按鈕與資料庫持久化控制（預設 `synthetic`，啟動時不發送任何外部請求）。以下環境變數僅用於調整真實 AIS 模式的來源與覆蓋網格設定：

| 變數 | 預設值 | 說明 |
|---|---|---|
| `AIS_REGION` | `taiwan_strait` | 預設具名關注海域識別碼（例如 `taiwan_strait`、`gulf_of_finland`、`norway_coast`） |
| `AIS_MERGE_MODE` | `false` | 是否啟用多來源合併去重（`true` / `false`） |
| `AIS_GRID_STEP_DEG` | `10.0` | 全球覆蓋網格步長（單位：度，須可整除 `180` 與 `360`） |
| `DIGITRAFFIC_USER` | `HarborSignalPlatform/1.0` | Fintraffic / Digitraffic（CC BY 4.0，免金鑰）建議填入的識別應用程式名稱 |
| `OPEN_WATERS_USER_AGENT` | `HarborSignalPlatform/1.0` | Open Waters AIS 建議填入的 `User-Agent` |
| `BARENTSWATCH_CLIENT_ID` | 空字串 | BarentsWatch / Kystverket（NLOD）選用 OAuth2 `client_credentials` 用戶端 ID，留空自動略過 |
| `BARENTSWATCH_CLIENT_SECRET` | 空字串 | BarentsWatch / Kystverket（NLOD）選用 OAuth2 密鑰，留空自動略過 |

`docker-compose.live.yml` 僅為相容性保留檔：`egress` 網路與上述非模式 AIS 設定已併入預設 `docker-compose.yml`（且 `docker-compose.live.yml` 的 `AIS_REGION` 預設值亦為 `taiwan_strait`），一般情況直接使用 `docker compose up --build` 即可。

模擬器指令會覆寫同一種子的原始批次與對帳檔。**資料庫裡若有舊版模擬器產生的批次（其對帳檔的 `injections.dark_target` 沒有 `placement` 欄位），請不要重新產生該對帳檔**：新檔案對不上該批次（見[升級既有資料庫](#升級既有資料庫)）。

## 網路開放範圍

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

## 更換地圖底圖

態勢地圖的底圖預設使用 OpenStreetMap。要改用其他圖磚服務，在 `.env`（或 shell 環境變數）**同時**設定下列兩個變數；兩者都留空即使用預設，只設一個會讓建置失敗：

- `VITE_TILE_URL`：圖磚網址範本。
- `VITE_TILE_ATTRIBUTION`：來源標示，視為可信任的 HTML 原樣呈現。

改動後須重新建置 `web` 映像：

```bash
docker compose up --build
```

`web` 的 Content-Security-Policy 會在建置時自動放行該圖磚來源，不需另改 nginx 設定。

建置時檢查下列格式，不符即建置失敗（範例見 [.env.example](../.env.example)）：

- 網址須為 `http://` 或 `https://` 開頭的完整網址，不可含帳號密碼。
- 主機名稱只能包含英數字、`.` 與 `-`：不支援 IPv6 位址，非英文網域請用 punycode。
- 變數只能使用 `{z}`、`{x}`、`{y}`、`{s}`、`{r}`，其中前三個必填。
- `{s}` 只能單獨作為主機名稱的第一段，其後至少還有兩段，且不可用於 IP 位址。

建置不會檢查下列事項，須自行確認：

- `{s}` 之後的網域是提供者自己控制的：CSP 會放行其下所有子網域，建置步驟無法辨識 `co.uk` 這類公共後綴。
- `{s}` 只會代入 `a`、`b`、`c`，提供者須有這三個子網域。
- 圖磚來源提供 256 px 的 XYZ 圖磚，且支援到縮放層級 19。

注意事項：

- 兩個值都會寫進公開的前端檔案，**網址裡不可放需要保密的金鑰**。
- 須遵守圖磚提供者的使用條款，來源標示依其要求填寫。
- 改用其他圖磚服務後，底圖資料若衍生自 OpenStreetMap，仍須標示 OpenStreetMap（見[第三方授權](limitations-and-ci.md#第三方授權)）。

前端開發伺服器（`npm --prefix apps/web run dev`）不讀專案根目錄的 `.env`，請把這兩個變數放在 `apps/web/.env.local` 或啟動它的 shell。開發伺服器不執行上述建置檢查：只設其中一個或網址含不支援的變數時，改用 OpenStreetMap。

## 容器限制

`docker-compose.yml` 為各容器設定資源上限與唯讀根檔案系統（`read_only: true`），只對需要暫存的路徑掛載 `tmpfs`：

| 服務 | 記憶體 | 行程與執行緒數 | `tmpfs` 掛載（經驗值） |
|---|---|---|---|
| `api`、`demo-data`、`db-setup` | 2 GiB | 256 | `/tmp`（1 GiB） |
| `db` | 1 GiB | 200 | `/var/run/postgresql`（16 MiB）、`/tmp`（64 MiB） |
| `web` | 512 MiB | 512 | `/tmp`（192 MiB）、`/etc/nginx/conf.d`（1 MiB） |

`web` 的 `tmpfs` 用量會計入 `mem_limit`，加上多筆 50 MiB 上傳緩衝空間，因此記憶體上限為 512 MiB（經驗值）。在根檔案系統唯讀的情況下，**寫入 `data/` 掛載目錄（`db` 為 `db-data` volume）以外的檔案，不是被拒絕就是隨容器結束而遺失（`tmpfs`）。**

`docker compose run` 啟動的 `api` 容器套用相同上限。所有容器另移除全部 Linux capability 並啟用 `no-new-privileges`。上限用來避免單一容器耗盡主機資源，不保證任何負載都足夠。

### 網路分隔與健康檢查

Compose 將容器分為四個網路：

| 網路 | 屬性 | 成員 | 用途 |
|---|---|---|---|
| `ingress` | 一般 | `web` | 僅供 `web` 對外發布埠 |
| `backend` | `internal: true` | `web`、`api` | `web` 轉發請求給 `api`，不連外 |
| `data` | `internal: true` | `db`、`db-setup`、`api`、`demo-data` | 資料庫存取專用，不連外；`web` 無法連到 `db` 或解析其名稱 |
| `egress` | 一般（非 internal） | `api` | 僅供 `api` 在使用者從前端切至真實 AIS 模式時對外連線（預設 `synthetic` 不發送外部請求） |

`web` 設定 `dns_opt: ["ndots:1"]`，並在處理請求時才向 Docker 內建 DNS 解析 `api`，只重建 `api` 容器時不必重啟 `web`，也不會把 `api` 這類單一標籤名稱轉送給外部 DNS。

各常駐服務的健康檢查：

- `api`：檢查 `/readyz`（探測資料庫是否可查詢；單次上限約 7 秒並以單一連線序列化，故 `timeout` 為 10 秒、`interval` 為 15 秒、`start_period` 為 30 秒、`retries` 為 3，經驗值）。資料庫中斷或無法連線時，`api` 會轉為 `unhealthy`。
- `web`：檢查靜態首頁 `/` 而非 `/healthz`，避免後端中斷時把 `web` 一併標記為不健康（`interval: 5s`、`timeout: 3s`、`start_period: 10s`、`retries: 3`）。
- `db`：以 TCP 連線執行 `pg_isready`（`interval: 5s`、`timeout: 3s`、`retries: 20`）。

## 資料目錄

`data/raw/` 與 `data/ground_truth/` 會掛載至 `api` 容器，模擬器寫出的批次與對帳檔可直接在本機查看。容器預設以 UID/GID `1000` 執行；若 `id -u` 的結果不是 1000，請在 `.env` 設定 `APP_UID` 與 `APP_GID`。

## 資料庫帳號

原始資料與稽核紀錄的唯讀保護是資料庫 trigger，超級使用者或資料表擁有者可以直接停用它，因此 Docker Compose 將帳號分成兩組：

- 管理帳號（`POSTGRES_USER`）：只交給 `db` 與一次性服務 `db-setup`。
- 執行期角色（`APP_DB_USER`）：`api`、`demo-data` 與 `docker compose run --rm api ...` 的指令使用。

`db-setup` 每次啟動都執行，成功結束後 `api` 才會啟動。它以管理帳號：

1. 套用尚未執行的 migration。
2. 建立或修復執行期角色：重設角色屬性、角色層級設定、密碼與資料表權限，並檢查限制確實生效；檢查不通過時不套用任何角色與權限變更。
3. 建立由執行期角色擁有的測試資料庫 `<資料庫名稱>_test`（已存在時改由它擁有）。容器內的 `pytest` 使用這個資料庫，不需要在正式資料庫建立 schema。

執行期角色不能更新、刪除或清空 6 張受 trigger 保護的 append-only 資料表（`raw_messages`、`event_dispositions`、`track_lineage_events`、`fusion_inference_records`、`workflow_audit_log`、`ais_mode_audit_log`），不能停用 trigger（包括改設 `session_replication_role`），不能在正式資料庫的 schema 建立物件或改寫 migration 紀錄，也不能建立角色或資料庫、切換成管理帳號。權限依資料表授予（見 `apps/api/db_roles.py`）：`schema_migrations` 只能查詢；共 9 張 `_APPEND` 資料表只能查詢與新增（上述 6 張受保護表加上 `ingest_batches`、`pipeline_runs`、`inference_records`）；其餘資料表依實際語句授予 `_UPSERT`、`_REPLACE` 或 `_MUTABLE`（含事件狀態與 `ais_runtime_settings`），供管線、本體、融合、工作流與處置使用。執行期角色仍可在 append-only 資料表新增紀錄：這項保護只阻止改寫既有紀錄，不阻止偽造的新增。

| 變數 | 預設值 | 說明 |
|---|---|---|
| `APP_DB_USER` | `harbor_app` | 執行期角色名稱，不可與 `POSTGRES_USER` 相同 |
| `APP_DB_PASSWORD` | `app-local-only` | 執行期角色密碼，不可與 `POSTGRES_PASSWORD` 相同 |

管理帳號與資料庫名稱的變數及限制見 [.env.example](../.env.example)。

- **既有的資料庫 volume**：執行 `docker compose up --build` 時，資料表結構、執行期角色與測試資料庫由 `db-setup` 自動建立或更新（下列拒絕情況除外）；舊版批次的管線結果仍須依[升級既有資料庫](#升級既有資料庫)重跑。
- **改用新的 `APP_DB_USER`**：舊角色仍保留登入與原有權限。密碼外洩時請更換 `APP_DB_PASSWORD`（帳號不變），下次啟動即套用；已改名者須手動刪除舊角色（步驟見 [.env.example](../.env.example)）。

`api` 沒有啟動時，先查看 `docker compose logs db-setup`。`db-setup` 遇到下列情況會以代碼 2 結束，`api` 因此不啟動：

- `APP_DB_USER` 與管理帳號相同，或兩組密碼相同。
- `APP_DB_USER` 指到的既有角色是超級使用者、其他角色的成員，或擁有資料庫物件。
- `<資料庫名稱>_test` 已存在，且是範本或由超級使用者擁有。請先將它改名（`ALTER DATABASE ... RENAME TO ...`），確認不再需要後才刪除。
- 等待資料庫鎖超過 60 秒。待其他工作結束後重試。
- 無法連線資料庫，或其他設定錯誤（訊息列於日誌）。

**預設帳號密碼是公開的，僅供本機使用。** 帳號分離防不了能在容器內執行程式碼、又知道管理密碼的人；沿用預設值時，任何人都知道管理密碼。管理密碼由 PostgreSQL 映像在建立資料庫 volume 時設定，`db-setup` 不會變更它；要使用自己的密碼，請在 volume 建立前設定 `POSTGRES_PASSWORD`。

## 啟動時自動載入的示範資料

`docker compose up --build` 啟動後，一次性服務 `demo-data` 會在 `api` 健康後檢查資料庫：若為空，就以亂數種子 `DEMO_SEED`（預設 `42`）產生合成資料並執行完整管線，同時寫出兩個檔案：

- `data/raw/seed-42.jsonl`：合成原始批次。
- `data/ground_truth/seed-42.json`：對帳檔，品質報告對帳與評估報告需要它。

檔名中的數字隨種子而變。載入完成前工作台是空的；若一直沒有資料，請查看 `docker compose logs demo-data`。資料庫已有其他資料時不會載入。

背景啟動可用 `docker compose up --build -d`。請不要加上不指定服務的 `--wait`：`db-setup` 與 `demo-data` 是執行完即結束的一次性服務，Compose 可能因此回報失敗。

停用自動載入（空字串）或改用其他種子：

```bash
DEMO_SEED= docker compose up --build    # 停用
DEMO_SEED=7 docker compose up --build   # 改用種子 7
```

也可寫在 `.env`。**切換種子需要空的資料庫**，已載入資料時改 `DEMO_SEED` 不會有任何作用。下列指令會刪除資料庫 volume，**本機資料庫內的所有資料（含匯入批次、事件處置與稽核紀錄）都會消失**：

```bash
docker compose down -v
```

若本機使用者的 UID 不是 `1000` 且未設定 `APP_UID`／`APP_GID`，資料仍會載入資料庫，但上述兩個檔案寫不進 `data/`，品質報告對帳與評估報告因此無法使用。依[資料目錄](#資料目錄)一節設定後重新執行 `docker compose up --build`，即會補回檔案（僅限以目前版本模擬器產生的批次）。

不使用 Docker 啟動時不會自動載入資料。

## 升級既有資料庫

本節適用於由舊版建立的資料庫（以下皆為合成資料）。凡是舊版建立的資料庫，都依下述步驟重跑即可：重跑不會產生重複的事件與資料（執行紀錄與[推論紀錄](limitations-and-ci.md#管線與執行)逐次新增），事件處置狀態與稽核紀錄保留。對帳檔 `data/ground_truth/seed-<種子>.json` 中 `injections.dark_target` 的項目沒有 `placement` 欄位（舊版產生的種子 42 原始批次，SHA-256 也與[量測結果](pipeline-and-evaluation.md#量測結果合成資料)所列不同），代表批次由舊版模擬器產生；但**有這個欄位不代表不需要重跑**。

目前版本改變了時間檢核、RF-AIS 關聯、跳變與 `ais_gap` 佐證規則（見[時間檢核與時鐘校正](pipeline-and-evaluation.md#時間檢核與時鐘校正)、[RF-AIS 關聯規則](pipeline-and-evaluation.md#rf-ais-關聯規則)、[`implausible_jump` 判定規則](pipeline-and-evaluation.md#implausible_jump-判定規則)、[`ais_gap` 的 RF 佐證](pipeline-and-evaluation.md#ais_gap-的-rf-佐證)），特徵版本也改為 `rf-features-2`，只重新啟動服務不會改變既有批次的結果。若僅升級容器設定（唯讀檔案系統、四個網路與 `/readyz` 健康檢查），只需執行 `docker compose up --build` 即可；升級後若原本使用單一預設網路，可能會留下舊的 `<project>_default` 網路，可用 `docker network ls` 檢視是否不再使用。另外，舊版的 `web` 發布在所有網路介面，目前版本預設只綁 `127.0.0.1`；原本從區網使用的人，需依[網路開放範圍](#網路開放範圍)設定 `WEB_BIND` 與 `EXTRA_ALLOWED_HOSTS`。

### 示範資料：清空重來

只用示範資料時，這是最簡單的做法。先備份或移除 `data/raw/` 與 `data/ground_truth/` 內的舊檔案（`.gitkeep` 除外），再清空資料庫並重新啟動。**`docker compose down -v` 會刪除資料庫 volume，本機資料庫內的所有資料（含匯入批次、事件處置與稽核紀錄）都會消失。**

```bash
docker compose down -v
docker compose up --build
```

### 保留既有資料：重跑管線

1. 重新建置並啟動。啟動時的 `db-setup` 服務自動套用尚未執行的 migration（目前至 `0017`），並建立或更新執行期角色與測試資料庫（見[資料庫帳號](#資料庫帳號)），事件處置狀態與稽核紀錄保留：
   - `0008`–`0009`：新增處置證據快照欄位、讓每次推論各留一筆紀錄。
   - `0010`–`0011`：航跡本體層資料表與航跡系譜不可變保護（`track_lineage_events` trigger）。
   - `0012`–`0013`：融合特徵、預測、異常與推論不可變保護（`fusion_inference_records` trigger）。
   - `0014`–`0015`：工作流案件、行動方案與工作流稽核不可變保護（`workflow_audit_log` trigger）。
   - `0016`–`0017`：AIS 執行期模式持久化（`ais_runtime_settings`）與模式切換稽核不可變保護（`ais_mode_audit_log` trigger）。

   `api` 沒有啟動時查看 `docker compose logs db-setup`。後續步驟要在服務執行中進行，請以 `-d` 背景啟動（或另開第二個終端機）：

   ```bash
   docker compose up --build -d
   ```

   `0009` 保留既有推論紀錄並依推論時間編號，單就這項改變不需要重跑。例外是特徵曾改變後又改回（例如改過 `[correlation]` 設定又改回，兩次都重跑過）：`GET /api/models` 的各類別偵測數可能過時。下面的步驟 2 即可更新；沒有其他重跑理由時，只需對受影響的批次重跑 `serve`。

2. **對每一個批次**執行完整管線（依序重跑 `normalize`、`dedupe_validate`、`enrich_correlate`、`serve`），由最早匯入的批次開始。資料管線頁與 `GET /api/batches` 的清單都是新者在前，所以要由下往上做。在工作台的資料管線頁選取批次後按「執行完整管線」，或呼叫 API 且不帶 `stage`。資料管線頁的批次清單每頁 20 個，以「上一頁」「下一頁」翻頁，因此從最後一頁開始。使用 API 重跑的範例：

   ```bash
   curl -H 'Content-Type: application/json' -d '{"batch_id":"<批次代號>"}' \
     http://localhost:8080/api/pipeline/run
   ```

   不使用 Docker 時，將 `http://localhost:8080` 改為 `http://127.0.0.1:8000`。

   舊版批次沒有新版本的特徵，只重跑 `serve` 會失敗（500 `pipeline_failed`）；新的關聯與特徵由 `enrich_correlate` 產生，須在 `serve` 之前執行。

   新的時間規則套用到既有資料後，時鐘快的站台在第一筆有效心跳之前的訊息可能被隔離，判定條件見[時間檢核與時鐘校正](pipeline-and-evaluation.md#時間檢核與時鐘校正)。

3. 批次之間有重複內容時，全部完成後**再對每一個批次重跑一次 `serve`**（按「服務與事件」的「重跑此階段」，或在上述請求加上 `"stage":"serve"`）。`serve` 會參考其他批次現行的 `ais_gap` 佐證；只跑一輪時，尚未重跑的批次仍保有舊規則的佐證，可能使某筆偵測既不在 `ais_gap` 事件、也沒有 `dark_target` 事件。只有一個批次，或批次內容互不重疊時，可略過這一步。
4. **不要重新產生舊版批次的對帳檔**，請保留原有檔案：目前的模擬器以相同種子產生的內容不同，新對帳檔對不上舊批次，而模擬器指令會同時覆寫原始批次與對帳檔。建立於加入 `station_degraded` 事件之前的對帳檔沒有站台標籤，這類批次的品質報告事件筆數比較與評估報告因此不含 `station_degraded`，重新產生對帳檔無法補回。

重跑前後的差異：

- RF-AIS 關聯的信心值多半會上升（不一定）。沒有指紋、且距離門檻內有多艘船的偵測，可能改關聯到另一艘船。
- 舊版留下、已沒有任何有效定位的船舶，要到 `serve` 重跑後才會從船舶清單移除。
- 請先重跑完成再處置事件。升級後、重跑前所做的處置，保存的是舊結果的證據快照，重跑後可能顯示為「處置後證據已變更」。
- 升級前的處置沒有證據快照。
- 兩筆定位時間相同的位置跳變事件，要重跑「服務與事件」階段後才會顯示判定用的距離門檻。

加入 `station_degraded` 事件之前建立的資料庫，在重跑完成前，含非 `online` 心跳的批次不會有 `station_degraded` 事件，品質報告的關聯統計顯示為無法取得，評估報告回 409。

## 資料庫備份與還原

專案提供 `scripts/db_backup.sh` 與 `scripts/db_restore.sh`（支援從第二個參數或 `DATABASE_URL` 環境變數讀取連線網址，不包含預設帳密或本機絕對路徑）：

- **PostgreSQL**：備份使用 `pg_dump --no-owner --no-acl`；還原使用 `psql --set ON_ERROR_STOP=1 --single-transaction`，任一語句失敗即回滾整個還原交易。
- **SQLite**：使用 Python `sqlite3.Connection.backup` 執行線上一致備份，還原時先寫入暫存檔再以 `os.replace` 原子替換目標檔案。

```bash
# 備份（以 DATABASE_URL 指定目標資料庫）
DATABASE_URL='postgresql://<使用者>:<密碼>@<主機>:5432/<資料庫>' \
  scripts/db_backup.sh backups/harbor.sql

# 還原
DATABASE_URL='postgresql://<使用者>:<密碼>@<主機>:5432/<資料庫>' \
  scripts/db_restore.sh backups/harbor.sql

# SQLite 線上備份與還原範例
scripts/db_backup.sh backups/local.db sqlite:///data/local.db
scripts/db_restore.sh backups/local.db sqlite:///data/local.db
```

備份檔含完整資料與稽核紀錄，請妥善保管並避免納入版控。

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

也可以不經 API，改用命令列執行管線，見[資料管線與品質報告](pipeline-and-evaluation.md#資料管線與品質報告)。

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

需要 [uv](https://docs.astral.sh/uv/)（Python 3.12）與 Node.js（`^22.22.2`、`^24.15.0` 或 `>=26.0.0`；容器與 CI 使用 24）。

```bash
# 後端測試（未設定 TEST_DATABASE_URL 時，PostgreSQL 案例會略過）
uv run --frozen pytest

# 連同 PostgreSQL 一起測試；完整執行需超級使用者帳號（見下方說明）
TEST_DATABASE_URL=postgresql://<使用者>:<密碼>@<主機>:5432/<資料庫> \
  REQUIRE_POSTGRES_TESTS=1 uv run --frozen pytest

# 後端、模擬器與評估腳本的型別檢查（strict mypy）
uv run --frozen --group typing mypy

# 模擬器與評估腳本
PYTHONPATH=.:apps uv run --frozen python -m simulator --seed 42
PYTHONPATH=.:apps uv run --frozen python -m eval.run

# 前端型別檢查、lint、測試與建置
npm --prefix apps/web ci
npm --prefix apps/web run lint
npm --prefix apps/web run typecheck
npm --prefix apps/web run test
npm --prefix apps/web run build
```

本機指令使用 `uv run --frozen`（不檢查也不更新 `uv.lock`）；CI 與 `apps/api/Dockerfile` 則使用 `--locked`，`uv.lock` 與 `pyproject.toml` 不一致時會直接失敗。

PostgreSQL 案例會建立的物件：

- 一般案例只建立臨時 schema，結束即刪除；帳號須能在該資料庫建立 schema。
- 資料庫角色的權限測試需要超級使用者，會建立並刪除臨時的**資料庫與角色**，請只指向可拋棄的測試伺服器。帳號不是超級使用者時這些測試會略過；設定 `REQUIRE_POSTGRES_TESTS=1` 時則改為失敗，因此搭配它執行完整測試需要超級使用者的 `TEST_DATABASE_URL`。

`docker compose run --rm api pytest` 已帶入 `TEST_DATABASE_URL`，以執行期角色連到 `<資料庫名稱>_test` 執行 PostgreSQL 案例；執行期角色不是超級使用者，角色權限測試會略過。
