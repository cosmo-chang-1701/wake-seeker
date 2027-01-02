# 系統架構、工作台與目錄結構

← 返回 [README](../README.md)

## 架構

### 資料流

```mermaid
flowchart LR
  sim["模擬器<br/>apps/simulator"]
  truth[("ground truth<br/>對帳檔")]
  ingest["匯入<br/>API、命令列或 demo-data"]
  subgraph pipeline["五階段資料管線"]
    s1["Landing"] --> s2["Normalize"] --> s3["Dedupe 與 Validate"] --> s4["Enrich 與 Correlate"] --> s5["Serve"]
  end
  db[("PostgreSQL")]
  api["REST API<br/>FastAPI"]
  web["web<br/>nginx 與 React"]
  check["品質報告對帳<br/>與事件偵測評估"]

  sim -->|合成原始批次| ingest --> s1
  s5 --> db --> api --> web
  sim -->|注入紀錄| truth
  truth -.-> check
  db --> check
```

管線各階段的資料都寫入同一個資料庫，圖中只畫出最後的寫入。ground truth 只供對帳與評估讀取，不進入任何管線階段。`python -m eval.run` 另在臨時目錄以臨時 SQLite 資料庫跑同一套管線（見[事件偵測評估](pipeline-and-evaluation.md#事件偵測評估)）。

每個事件都能沿著下列關聯鍵回溯到原始訊息原文：

```mermaid
flowchart LR
  event["events<br/>候選事件"] -->|event_correlations| correlation["correlations<br/>關聯紀錄"]
  correlation -->|anchor_raw_id、matched_raw_id| normalized["normalized_messages<br/>正規化紀錄"]
  normalized -->|raw_id| raw["raw_messages<br/>原始訊息原文"]
```

### 技術組成

- 後端：Python 3.12、FastAPI、Pydantic、psycopg 3；相依以 `uv` 鎖定，對外 API 契約匯出於 [apps/api/openapi.json](../apps/api/openapi.json)。
- 資料庫：PostgreSQL 17；不使用 Docker 時可用 SQLite。
- 前端：React、TypeScript（`strict`）、Vite、Tailwind CSS v4、visx、Leaflet，由非特權版 nginx 提供靜態檔並反向代理 `/api` 與 `/healthz`。
- 執行與檢查：Docker Compose、GitHub Actions、pytest、Vitest、mypy（`strict`）、oxlint（前端 lint，規則見 [apps/web/.oxlintrc.json](../apps/web/.oxlintrc.json)）。

### API 契約鏈

後端與前端的 API 型別依下列順序同步，變更後端 schema 或 FastAPI 路由後須重新產生並提交（指令見[固定版本的更新](limitations-and-ci.md#固定版本的更新)）：

1. **後端 Schema**：`apps/api/schemas/` 與各路由的 Pydantic 模型、錯誤回應宣告（`api.errors.ERROR_CATALOG`）。
2. **`apps/api/openapi.json`**：由 `api.openapi_export` 自 FastAPI 應用程式匯出的 OpenAPI 規格檔；測試會檢查檔案與程式碼一致。
3. **產生的型別檔**：由 `openapi.json` 產生的 TypeScript 型別（透過 `npm --prefix apps/web run generate:api` 更新）。
4. **`apps/web/src/api/types.ts`**：前端其餘程式碼統一引用的 API 與領域型別介面。

### 設計決策

| 決策 | 理由 | 相關規格 |
|---|---|---|
| 原始資料只增不改，`raw_messages` 以資料庫 trigger 拒絕更新與刪除 | 時間校正、去重等結果都另存於後續階段，任何時候可回到原文重新推導 | [資料管線](spec/04-pipeline.md) |
| 全流程冪等：以（來源, 內容雜湊）去重，事件編號只由類型與錨點紀錄決定 | 重複匯入與單階段重跑不產生重複的資料與事件，事件重跑後仍保有處置狀態。[開發守則](../.claude/CLAUDE.md) §2.7 要求記錄每次推論；本專案據此把 §2.2 的「重複紀錄」與[驗收條件](spec/08-milestones.md)第 2、6 項解讀為資料與事件，不含[執行紀錄](limitations-and-ci.md#管線與執行) | [資料管線](spec/04-pipeline.md)、[驗收標準](spec/08-milestones.md) |
| 驗證失敗的資料移入 `quarantine` 並記錄原因，不丟棄 | 每一筆收到的訊息都有去向，收支與筆數可以對帳 | [資料管線](spec/04-pipeline.md) |
| ground truth 與管線隔離，管線階段不匯入模擬器也不讀對帳檔 | 品質統計與事件判定不受預期答案影響 | [合成資料](spec/03-simulator.md) |
| 系統只提出候選事件，由人員處置；稽核紀錄只能新增，並保存處置當下的證據快照 | 管線重跑會覆寫事件與關聯，沒有快照就無法得知當時依據什麼判斷 | [事件與處置](spec/05-correlation-events-ml.md) |
| 手寫 SQL 與 migration，不使用 ORM | 規格指定；migration 中兩種資料庫方言有差異的部分分檔撰寫 | [技術架構](spec/02-architecture.md) |
| 管理帳號與執行期資料庫帳號分開（規格未要求，本專案自行加上） | trigger 可被超級使用者或資料表擁有者停用，故處理外部輸入的服務使用受限角色（見[資料庫帳號](installation-and-operations.md#資料庫帳號)） | [技術架構](spec/02-architecture.md) |

## 工作台

全部頁面都標示「合成資料」。

- **態勢總覽**（`#/overview`，首頁）：監測船舶數、待確認事件、感測站健康與資料品質分數水平指標帶、以 visx 繪製的事件趨勢堆疊長條圖，以及待處理事件的快速跳轉。點「待確認事件」指標開啟只列待確認事件的清單。
- **態勢地圖**：船舶最新位置、選取船舶的軌跡、RF 偵測點、事件與 `dark_target` 不確定範圍圈，可開關圖層，並可從地圖處置事件。尚未完成關聯的偵測顯示為「尚未關聯」。座標完全相同的事件（例如同一站台的多次異常）圖示會環狀散開。「重新載入」會重新取得船舶、RF 偵測、事件與選取中的軌跡。頁首顯示兩個時間：「地圖資料載入時間」是畫面上各來源中最早一次請求的送出時間（瀏覽器時鐘），「已載入合成資料最新時間」是已載入資料本身的最新時間。地圖下方的「以表格檢視 RF 偵測」預設收合，展開後列出已載入的偵測。載入筆數有上限，超出時畫面會註明（見[工作台顯示上限](limitations-and-ci.md#工作台顯示上限)）。（`#/map`）
- **事件清單**：依類型與狀態篩選，每頁 200 筆，以「上一頁」「下一頁」翻頁；網址 `#/events?status=<狀態>`（`pending`、`confirmed`、`false_positive`、`monitoring`）直接開啟該狀態的清單。展開後可看判定依據、證據鏈（關聯紀錄與原始訊息）、信心值組成（僅比對到 AIS 的 RF-AIS 關聯有）、AIS 軌跡片段（`dark_target` 與 `station_degraded` 事件沒有）與稽核軌跡（含處置當下的證據快照與是否已變更）。兩筆定位時間相同的位置跳變事件算不出航速，判定依據改列同時刻容許距離；舊版寫入的事件顯示「未記錄」，重跑「服務與事件」階段後顯示。（`#/events`）
- **資料管線**（`#/pipeline`）：批次清單（每頁 20 個，翻頁時保留選取的批次）、各階段筆數與耗時、品質報告對帳結果、`quarantine` 隔離資料檢視，以及單階段重跑。可手動重新載入；品質報告、隔離資料與執行紀錄載入失敗時可分別重試。
- **系統狀態**（`#/system`）：感測站心跳與時鐘偏移、模型版本與推論統計，以及合成資料的評估報告（precision／recall）。手動選取的評估批次在重新載入後保留。
- **示範角色**：桌面版左側導覽軌（行動版頁首）可切換值班操作員、資料工程師、系統管理員。角色只會記錄在稽核紀錄中，不是權限控管；系統沒有帳號與登入，請勿對外公開服務。預設只接受本機連線，開放區網前請先閱讀[網路開放範圍](installation-and-operations.md#網路開放範圍)的警告。

關閉事件明細後，鍵盤焦點回到原本的事件標記或清單列（該項已不存在時移到地圖或清單）。頁面顯示發生錯誤時，導覽列仍可使用，可重試或改看其他頁面。

地圖底圖的圖磚預設取自 OpenStreetMap，需要瀏覽器能連上網際網路。尚未成功載入任何圖磚前，累積 3 次錯誤或超過 8 秒（皆為經驗值）即改顯示經緯度格線，可按「重試載入底圖」再試一次。改用其他圖磚來源見[更換地圖底圖](installation-and-operations.md#更換地圖底圖)。

## 目錄結構

```text
apps/
  api/          FastAPI 服務、資料管線、設定檔、SQL migration 與測試
  simulator/    合成資料模擬器
  web/          React + Vite + TypeScript + Tailwind CSS + visx + Leaflet 前端
eval/           評估腳本、評估設定與測試
data/
  raw/          模擬器產生的合成原始批次（不納入版控）
  ground_truth/ 模擬器問題注入對帳檔（不納入版控）
docs/
  SPEC.md       系統規格書（章節目錄）
  spec/         各章節規格
  images/       README 使用的工作台畫面（合成資料）
  architecture.md                系統架構、工作台與目錄結構
  installation-and-operations.md 安裝、部署與維運指南
  api-reference.md               REST API 與處置規格
  pipeline-and-evaluation.md     資料管線、判定規則與事件偵測評估
  limitations-and-ci.md          已知限制、持續整合與第三方授權
.github/        CI 工作流程、Dependabot 設定與檢查腳本
.claude/        AI 輔助開發守則
docker-compose.yml
```

[.claude/CLAUDE.md](../.claude/CLAUDE.md) 是本專案 AI 輔助開發時使用的開發守則。
