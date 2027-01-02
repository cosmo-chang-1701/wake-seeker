# Harbor Signal Platform

[![CI](https://github.com/cosmo-chang-1701/wake-seeker/actions/workflows/ci.yml/badge.svg)](https://github.com/cosmo-chang-1701/wake-seeker/actions/workflows/ci.yml)

本機可執行的民用海事感測資料平台，將模擬或可選真實 AIS 來源回傳的訊號經保存、清洗、正規化、品質檢核與跨來源關聯，轉換為態勢地圖、航跡本體、事件稽核與人工決策工作台。

本 repository 名稱為 `wake-seeker`，產品名稱為 Harbor Signal Platform。**預設模式之所有資料皆為合成資料**，不代表任何真實船舶、感測站或事件；合成船舶 MMSI 一律以 `999` 開頭（見 [apps/simulator/settings.py](apps/simulator/settings.py)）。

## 民用定位與排除

本專案僅限**海事安全、搜救輔助、港口與海岸監測、執法輔助的人工決策支援**，排除任何攻擊性或自動化目標指派功能。所有候選事件、風險分數與行動方案（COA）建議皆須由人工覆核確認，並寫入不可變稽核紀錄。

## 資料邊界與誠實聲明

- **合成／真實總開關隔離**：已移除 `AIS_MODE` 環境變數，改由左側指揮軌與「系統狀態」頁的即時切換按鈕控制並持久化至資料庫（預設 `synthetic`），且受 `X-Actor-Role` RBAC 權限檢查與不可變稽核保護（`ais_mode_audit_log`）。合成模式絕不呼叫外部 AIS API；真實模式（`live`）絕不退回或混入合成資料，若該海域無可用真實來源則回傳空批次與明確提示。
- **真實模式不宣稱偵測效能**：缺乏獨立 ground truth 時，品質報告標記 `data_mode = "live"` 與 `reconciliation.status = "no_ground_truth"`，而 M6 風險評估與 M8 分層重播標記 `performance_claim_allowed = false`，不宣稱 precision／recall／F1。
- **無 RF 資料優雅降級**：真實模式僅提供 AIS 來源時，RF 相關特徵維持 `null`，並明確列出無法偵測的三類事件型別（`dark_target`、`ais_gap`、`station_degraded`；僅 `implausible_jump` 可評估），不偽造缺席感測器訊號。
- **時效僅採定位時間**：資料新鮮度與冷凍快照閘門僅以 `position_at` 計算年齡，避免舊快取因 `received_at` 較新而被誤判為即時資料。
- **人工確認與不可變稽核**：關鍵資料表（`raw_messages`、`event_dispositions`、`fusion_inference_records`、`workflow_audit_log`、`track_lineage_events`、`ais_mode_audit_log`）以 append-only 限制防止覆寫與刪除；其中 `GET /api/audit/events` 統一查詢 5 張稽核表（`workflow_audit_log`、`event_dispositions`、`track_lineage_events`、`fusion_inference_records`、`ais_mode_audit_log`）並依角色執行欄位遮罩，`GET /api/ais-sources/audit` 另提供未遮罩之路由切換與模式切換明細，`raw_messages` 則為原始遙測原文表。

<table>
  <tr>
    <td width="50%" valign="top"><img src="docs/images/overview.png" width="100%" alt="態勢總覽頁：左側導覽軌、監測船舶數與待確認事件等水平指標帶，以及以 visx 繪製、依事件類型分色的事件趨勢圖（合成資料）"><br>態勢總覽</td>
    <td width="50%" valign="top"><img src="docs/images/pipeline.png" width="100%" alt="資料管線頁：批次清單、五個階段的順序編號與筆數耗時，以及與 ground truth 對帳的資料品質報告（合成資料）"><br>資料管線與品質對帳</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><img src="docs/images/map-event.png" width="100%" alt="態勢地圖頁：地圖上的船舶與 RF 偵測點，右側為選取的無 AIS 目標事件明細（合成資料）"><br>態勢地圖與事件明細</td>
    <td width="50%" valign="top"><img src="docs/images/event-evidence.png" width="100%" alt="事件清單頁：左側為候選事件清單，右側為判定依據、分類機率與證據鏈（合成資料）"><br>事件清單與證據鏈</td>
  </tr>
</table>

畫面中的船舶、偵測與事件皆為合成資料；地圖底圖 © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors。

## 核心功能與工作台導覽

已完成里程碑 M1 至 M8（基礎規格 M1–M4 見 [docs/SPEC.md](docs/SPEC.md)，M5–M8 升級實作見 [docs/upgrade-progress.md](docs/upgrade-progress.md)）：

- **固定種子模擬器與五階段管線**：產生 24 小時合成感測批次與獨立對帳檔，依序執行 Landing、Normalize、Dedupe & Validate、Enrich & Correlate、Serve，異常資料隔離至 `quarantine`。
- **候選事件與證據追溯**：提出 `dark_target`、`ais_gap`、`implausible_jump`、`station_degraded` 四類候選事件，皆可追溯至原始訊息原文。
- **AIS 來源路由與覆蓋網格**：支援合成／真實總開關、10°×10° 全球覆蓋網格、15 個具名海域、時效與冷凍快照閘門、`N=3` 遲滯恢復與 `429` 退避。
- **航跡本體與可逆系譜（M5）**：維護航跡狀態機、不確定橢圓、AIS↔RF 關聯決策與可復原之系譜稽核紀錄。
- **融合特徵、預測、異常偵測與基準評估（M6）**：提供 16 項版本化特徵、無船隻洩漏評估、大圓軌跡預測、五類異常偵測與可解釋風險評估（純 Python 標準函式庫，無新增第三方 ML 套件）。
- **輕量 RBAC、決策工作流與民用行動方案（M7）**：四角色（`viewer`／`operator`／`approver`／`admin`）權限矩陣、六狀態案件看板、SLA 逾期升級、五種民用行動方案權重排序與硬核准交易稽核。
- **確定性情境重播、A/B 比較與即時推送（M8）**：支援六階段重播、分層評估與 Markdown 報告、三維度 A/B 比較（規則 vs ML、閾值 A/B、COA 權重 A/B）、`WS /api/ws/events` 心跳推送、統一 RBAC 稽核遮罩與雙重方言備份腳本。

工作台包含七個頁面（詳細說明見[工作台細節](docs/architecture.md#工作台)與[處置與稽核](docs/api-reference.md#處置與稽核)）：

- **態勢總覽**（`#/overview`）：監測船舶、待確認事件、感測站健康與資料品質分數，以及 24 小時事件趨勢圖。
- **態勢地圖**（`#/map`）：顯示船舶位置與軌跡、RF 偵測點、事件與不確定範圍圈，支援圖層開關與地圖處置。
- **事件清單**（`#/events`）：依類型與狀態篩選、每頁 200 筆，檢視判定依據、證據鏈、軌跡片段與含證據快照的稽核紀錄；`#/events?status=<狀態>` 直接開啟該狀態的清單。
- **資料管線**（`#/pipeline`）：檢視批次與各階段筆數耗時、對帳報告、`quarantine` 隔離資料，並支援單階段重跑。
- **系統狀態**（`#/system`）：檢視感測站心跳與時鐘偏移、模型推論統計、單批次事件偵測評估報告，以及 AIS 資料來源狀態、授權、10°×10° 覆蓋網格與切換稽核紀錄。
- **航跡本體**（`#/tracks`）：檢視航跡狀態機與來源欄位（`source`、`station`、`position_at`、`age_s`）、不確定橢圓 SVG、時間軸，並支援狀態轉移、合併、拆分、系譜復原與關聯決策。
- **工作流與方案**（`#/workflow`）：提供開發／測試用 RBAC 角色切換器，並同步連動六欄案件看板、SVG 空間位置分布圖（自動標示 `°N`/`°S`、`°E`/`°W`）與案件明細／民用 COA 權重調整／核准駁回／任務執行回填／不可變稽核時間軸。

## 外部資料來源目錄與 Attribution

預設啟動後為離線 `synthetic` 模式且不會發出任何外部請求。透過前端切換按鈕（或 `POST /api/ais-sources/mode`，僅限 `operator`／`approver`／`admin`）切換至 `live` 模式時，系統僅使用以下已實作之真實來源（詳見 [apps/api/ais_sources/catalog.py](apps/api/ais_sources/catalog.py)）：

| 來源 | 類型 | 授權條款與 Attribution 要求 | 憑證 | 說明與限制 |
| --- | --- | --- | --- | --- |
| **Digitraffic**（Fintraffic） | `official_live` | **CC BY 4.0**（`Fintraffic / digitraffic.fi, CC BY 4.0`，須標註已正規化） | 免金鑰 | 涵蓋芬蘭與波羅的海／芬蘭灣沿岸；`/locations` 無 `bbox` 參數需客戶端過濾，須帶 `gzip` 與 `Digitraffic-User`。 |
| **Open Waters**（`ais.openwaters.io`） | `volunteer_live` | 彙整上游條款（`Aggregated upstream terms (verbatim attribution)`；須依回應 `attribution` 字典逐字原樣保留原文） | 免金鑰 | 全球沿岸志工彙整來源；部分區域可能為單站或快照凍結，存在截斷與輪詢節流（建議間隔 ≥ 60 秒）。 |
| **BarentsWatch**（Kystverket） | `official_live` | **NLOD**（Norwegian Licence for Open Government Data） | `BARENTSWATCH_CLIENT_ID`／`BARENTSWATCH_CLIENT_SECRET` | 涵蓋挪威沿岸與鄰近海域；採 OAuth2 `client_credentials`（`scope=ais`），未設定憑證時自動略過。 |
| AISHub | `volunteer_live`（僅文件佔位） | Contribution-based AIS sharing | 須貢獻地面站 | 尚未實作連線。 |
| Global Fishing Watch | `historical`（僅文件佔位） | GFW API Terms（非即時歷史圖層） | 須申請帳號 | 尚未實作連線。 |
| 付費商業衛星 AIS | `official_live`（僅文件佔位） | Commercial license required | 商業授權 | 尚未實作連線；公海盲區須仰賴付費衛星資料補足。 |

## 已知限制

- **台灣海峽無免費即時源**：目前無免費且穩定的官方即時公開 API 覆蓋台灣海峽；啟用真實模式查詢該區時，不會偽造或退回合成資料。
- **荷莫茲僅單站**：相關海域在免費志工來源中可能僅有單一接收站回報，覆蓋與更新頻率極為有限。
- **快照可能凍結**：免費彙整或志工來源可能回傳長時間未更新之舊快照；系統依 `position_at` 計算年齡並於中位數超過門檻時阻擋整批資料。
- **官方源僅覆蓋本國水域**：如 Digitraffic（芬蘭／波羅的海）與 BarentsWatch（挪威沿岸）等免費官方來源僅涵蓋各自管轄海域，不涵蓋全球範圍。
- **公海免費源不存在**：離開沿岸地面站接收範圍後無免費即時 AIS 來源，公海覆蓋需仰賴商業衛星 AIS 授權。
- 其餘系統與管線限制（單機鎖、批次邊界、展示上限等）詳見[已知限制與 CI](docs/limitations-and-ci.md)。

## 快速開始

需要 Git 與 Docker Compose v2（`docker compose` 指令）。

### 預設模式（100% 離線合成資料）

```bash
git clone https://github.com/cosmo-chang-1701/wake-seeker.git
cd wake-seeker

docker compose up --build                                  # 一鍵啟動完整系統（預設離線合成模式）
docker compose run --rm api pytest                         # 執行後端測試
docker compose run --rm api python -m simulator --seed 42  # 產生合成資料
docker compose run --rm api python -m eval.run             # 執行評估報告
```

啟動後開啟 <http://localhost:8080>（首頁為態勢總覽）。空資料庫啟動時會自動載入種子 `42` 的示範用合成資料；預設僅綁定本機連線，工作流 RBAC 標頭為輕量示範機制（非完整帳號登入系統）。

### 切換真實 AIS 來源（選用設定）

預設 `docker-compose.yml` 已包含 `api` 的 `egress` 網路與選用非模式 AIS 環境變數（`AIS_MODE` 環境變數已移除；`docker-compose.live.yml` 僅作向後相容保留），啟動後可直接從左側指揮軌或「系統狀態」頁切換合成／真實模式（切換僅更新持久化狀態與路由器開關，不會在背景自動抓取外部 API）。

```bash
cp .env.example .env
# 視需要調整 AIS_REGION（預設 taiwan_strait）、AIS_MERGE_MODE、可選 AIS_GRID_STEP_DEG（預設 10.0）等；
# DIGITRAFFIC_USER 與 OPEN_WATERS_USER_AGENT 留空時預設為 HarborSignalPlatform/1.0；
# 若需啟用 BarentsWatch，請自行於 .env 填入 BARENTSWATCH_CLIENT_ID 與 BARENTSWATCH_CLIENT_SECRET。
docker compose up --build
```

### 資料庫備份與還原

提供支援 PostgreSQL（`pg_dump`／`psql --single-transaction`）與 SQLite（`sqlite3.Connection.backup` 線上一致備份）之腳本；連線字串透過第二參數或環境變數 `DATABASE_URL` 傳入，不包含任何預設帳密：

```bash
# 備份
./scripts/db_backup.sh backups/harbor.sql "postgresql://<user>:<password>@<host>:5432/<dbname>"
./scripts/db_backup.sh backups/harbor.db "sqlite:///data/harbor.db"

# 還原
./scripts/db_restore.sh backups/harbor.sql "postgresql://<user>:<password>@<host>:5432/<dbname>"
./scripts/db_restore.sh backups/harbor.db "sqlite:///data/harbor.db"
```

- 手動匯入批次（對應資料管線頁提示）：請參閱[匯入自己的批次](docs/installation-and-operations.md#匯入自己的批次)。
- 進階設定、區網開放、資料庫帳號、升級既有資料庫與非 Docker 執行：請參閱[安裝、部署與維運指南](docs/installation-and-operations.md)。

## 文件導覽

| 文件 | 說明 |
|---|---|
| [docs/SPEC.md](docs/SPEC.md) | 系統規格書（M1–M4 需求與驗收標準） |
| [docs/upgrade-progress.md](docs/upgrade-progress.md) | 階段升級紀錄（C0–C8 實作摘要、驗證矩陣與安全掃描紀錄） |
| [docs/architecture.md](docs/architecture.md) | 系統架構、資料流圖、技術組成、設計決策、工作台明細與目錄結構 |
| [docs/installation-and-operations.md](docs/installation-and-operations.md) | 安裝設定、網路與容器隔離、資料庫帳號、升級與手動匯入 |
| [docs/api-reference.md](docs/api-reference.md) | REST API 端點、OpenAPI、錯誤碼、處置稽核與 API 指標 |
| [docs/pipeline-and-evaluation.md](docs/pipeline-and-evaluation.md) | 管線 CLI、對帳指標、判定規則與事件偵測評估 |
| [docs/limitations-and-ci.md](docs/limitations-and-ci.md) | 已知限制、持續整合、Dependabot、固定版本更新與第三方授權 |

## 授權

本 repository 自行撰寫的程式碼與文件以 [MIT License](LICENSE) 授權。MIT 不涵蓋的第三方資料、服務與套件見[第三方授權](docs/limitations-and-ci.md#第三方授權)。
