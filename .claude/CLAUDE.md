# CLAUDE.md — Harbor Signal Platform 開發守則

動工前先閱讀 `docs/SPEC.md` 與對應現行文件。`docs/spec/01-scope.md`～`08-milestones.md` 已定位為 **歷史 v1（M1–M4）凍結基線**（保留原條文供追溯）；現行 **M1–M8** 實作與規範請以 [升級進度紀錄](../docs/upgrade-progress.md)、[系統架構](../docs/architecture.md)、[API 參考](../docs/api-reference.md)、[資料管線與評估](../docs/pipeline-and-evaluation.md) 及 [已知限制與持續整合](../docs/limitations-and-ci.md) 為準。規格或文件出現衝突時，於回報中明確指出，禁止自行刪改凍結基線原條文。

## 1. 開發狀態、順序與架構約束

- **里程碑狀態**：M1–M8 已全數完成（詳見 `docs/upgrade-progress.md`）；後續擴充須循既有模組邊界、嚴格契約與完整測試推進，避免破壞既有 M1–M8 行為與歷史追溯性。
- **架構與相依約束**：維持手寫 SQL migration（雙重方言 PostgreSQL／SQLite）與無 ORM 架構；`apps/api/ais_sources/`、`apps/api/ontology/`、`apps/api/fusion/`、`apps/api/workflow/`、`apps/api/replay/` 遵循既有分層，未經核准禁止自行引入重量級外部框架、訊息佇列或完整帳號驗證系統。
- **真實／合成資料模式**：`AIS_MODE` 環境變數已移除，改由前端即時切換按鈕與資料庫 `ais_runtime_settings` 持久化控制（預設離線 `synthetic`），並透過 `POST /api/ais-sources/mode` 記錄至 `ais_mode_audit_log`。

## 2. 核心實作規則

1. **原始資料與不可變稽核表（6 張 append-only 表）**：`raw_messages`、`event_dispositions`、`track_lineage_events`、`fusion_inference_records`、`workflow_audit_log`、`ais_mode_audit_log` 受資料庫 trigger（阻擋 `UPDATE`／`DELETE`，PostgreSQL 另阻擋 `TRUNCATE`）與受限執行期角色雙重保護；所有校正、處置、系譜復原與模式變更皆僅追加紀錄。
2. **全流程冪等**：重複匯入同批次或單獨重跑任一管線階段，均不得產生重複的資料與事件（以內容雜湊 + 來源為去重鍵）；推論紀錄與執行紀錄則逐次新增。
3. **隔離不丟棄**：驗證失敗資料一律移入 `quarantine` 並記錄原因；品質報告須與 ground truth 對帳並明示任何差異（真實 AIS 模式無 ground truth 對帳，且缺 RF 時須誠實標示 `rf_available=false` 與 `unavailable_event_types`）。
4. **全鏈路可追溯**：所有事件必須保留指向關聯紀錄、正規化資料與 `raw_messages` 原文的關聯鍵；`track_lineage_events` 與 `event_dispositions` 保存可逆系譜與證據快照。
5. **人機邊界與輕量 RBAC**：系統僅輸出候選事件、風險分數與可檢視信心值組成，禁止自動處置事件；人工處置與工作流操作必須寫入稽核表。AIS 模式切換、M7 工作流與統一稽核遮罩透過 `X-Actor-Role` 標頭（`viewer`／`operator`／`approver`／`admin`）執行輕量 RBAC 檢查（缺漏、無效或越權回 403 `permission_denied`，統一稽核省略標頭時 fail-closed 退回 `viewer`）；此機制**非**真實身分驗證，仍不可對外公開服務。
6. **設定外置與即時計算**：時間窗、距離門檻、信心權重與事件門檻放設定檔（註明為經驗值）；dashboard 指標全由查詢即時計算，禁止寫死。
7. **模型可替換**：管線分類器遵循 `Classifier` protocol（`rule-baseline`）；M6 融合評估模組採純 Python 確定性實作並防範船隻／時間洩漏；每次推論完整記錄模型名稱、版本、特徵版本、輸出與耗時。
8. **API 契約同步**：變更後端 Pydantic schema 或 FastAPI 路由後，須依序重新產生並同步 `apps/api/openapi.json` 與 `apps/web/src/api/schema.generated.ts`，並更新 `apps/web/src/api/types.ts`、`client.ts`、`contract.ts`（`X-Actor-Role` 自 `Request.headers` 讀取，`WS /api/ws/events` 不納入 OpenAPI HTTP 契約）。

## 3. 程式風格與命名規範

- **Python**：完整型別標註，函式單一職責；管線各階段獨立為可單測、可重跑之函式；SQL 須確保 PostgreSQL 與 SQLite 測試模式相容或明確分離；通過 `mypy --strict` 檢查。
- **TypeScript**：啟用 `strict` mode，禁止使用 `any` 與 `@ts-*`；所有 API 回應型別對齊後端 Schema，由 `apps/web/src/api/schema.generated.ts` 產生並集中匯出於 `apps/web/src/api/types.ts`。
- **領域命名**：統一使用 `vessel`, `station`, `detection`, `correlation`, `event`, `quarantine`, `track`, `lineage`, `workflow`, `action_plan`，避免無意義命名（如 `data1`, `temp`, `handler2`）。
- **語言與註解**：介面與文件使用台灣繁體中文；程式碼識別字可用英文，註解以繁體中文說明「為什麼」（包含經驗值來源），不複述程式動作。
- **Git Commit**：使用英文祈使句，依里程碑或任務單元提交（例：`docs: align frozen v1 spec baseline and CLAUDE rules`）。

## 4. 專案邊界與交付檢查

- **資料與內容純淨**：全 repo（程式碼、文件、註解、種子資料、commit）不得包含任何真實組織／公司名稱、個人背景資訊、密鑰或本機絕對路徑；所有合成評估與儀表板數據清楚標示為合成資料，真實模式則標示來源歸屬與「無對帳」。
- **必備專案檔案**：
  - `LICENSE`：MIT License（Copyright: Cosmo Chang）
  - `.gitignore`：排除 `.env`、資料庫檔、`node_modules`、建置產物
  - `.env.example`：範本環境變數（不含真實密鑰與已移除之 `AIS_MODE`）
  - `.github/workflows/ci.yml`：執行後端 `pytest` 分片、`mypy`、前端 lint/typecheck/test/build、版本固定檢查、`docker compose` 與網路／資料庫權限邊界驗證
- **完工前掃描**：交付前全文搜尋確認無違規名稱、密鑰與本機絕對路徑。

## 5. 測試、指令與回報格式

### 必備測試涵蓋
- **後端（pytest）**：去重冪等、時間校正、品質報告對帳、關聯信心計算、4 類事件產生、6 張 append-only 表與 RBAC／`X-Actor-Role` 邊界、OpenAPI 契約一致性。
- **模擬器**：相同種子執行兩次，輸出雜湊完全一致。
- **前端**：`generate-api-types.mjs --check`、`oxlint`、`tsc --noEmit`、`vitest` 與 `build` 通過；地圖、處置、航跡本體、工作流與資料模式切換具備測試或驗證紀錄。

### 標準指令（須與 README 保持一致）
```bash
docker compose up --build                                  # 一鍵啟動完整系統
docker compose run --rm api pytest                         # 執行後端測試
docker compose run --rm api python -m simulator --seed 42  # 產生合成資料
docker compose run --rm api python -m eval.run             # 執行評估報告
```

### 回報格式
每個里程碑或任務完成時，以繁體中文回報，依序包含：
1. **完成範圍**：對應的里程碑／檢查點與現行文件或 `docs/SPEC.md` 章節。
2. **驗證結果**：實際執行的指令與結果；失敗或略過的項目須明示原因。
3. **規格衝突與差異**：凍結基線與現行實作的差異，以及品質報告與 ground truth 的對帳差異；無則寫「無」。
4. **交付前掃描**：違規名稱、密鑰與本機絕對路徑的掃描結果。
5. **未完成事項**：待使用者決定或後續處理的項目。
