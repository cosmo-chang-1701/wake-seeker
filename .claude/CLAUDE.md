# CLAUDE.md — Harbor Signal Platform 開發守則

動工前先完整閱讀 `docs/SPEC.md`。規格衝突時以 `docs/SPEC.md` 為準，並於回報中明確指出衝突，禁止自行修改規格。

## 1. 開發順序與架構約束

- 嚴格依 `docs/SPEC.md` 里程碑 **M1 → M2 → M3 → M4** 順序推進；當前里程碑通過完成標準後方可進入下一階段，禁止跳作前端再補管線。
- 嚴格遵守 `docs/SPEC.md` 的技術選型與 v1 排除清單，禁止自行引入 ORM、訊息佇列、帳號系統或其他更重架構。

## 2. 核心實作規則

1. **原始資料不可變**：`raw_messages` 僅寫入，禁止更新或刪除；所有校正（如時間偏移）皆於後續階段產生並保留紀錄。
2. **全流程冪等**：重複匯入同批次或單獨重跑任一管線階段，均不得產生重複紀錄（以內容雜湊 + 來源為去重鍵）。
3. **隔離不丟棄**：驗證失敗資料一律移入 `quarantine` 並記錄原因；品質報告須與 ground truth 對帳並明示任何差異。
4. **全鏈路可追溯**：所有事件必須保留指向關聯紀錄、正規化資料與 `raw_messages` 原文的關聯鍵。
5. **人機邊界**：系統僅輸出候選事件與可檢視的信心值組成，禁止自動處置事件；人工處置必須寫入稽核表。
6. **設定外置與即時計算**：時間窗、距離門檻、信心權重與事件門檻放設定檔（註明為經驗值）；dashboard 指標全由查詢即時計算，禁止寫死。
7. **模型可替換**：分類器遵循 `Classifier` protocol；每次推論完整記錄模型名稱、版本、特徵版本、輸出與耗時。

## 3. 程式風格與命名規範

- **Python**：完整型別標註，函式單一職責；管線各階段獨立為可單測、可重跑之函式；SQL 須確保 PostgreSQL 與 SQLite 測試模式相容或明確分離。
- **TypeScript**：啟用 `strict` mode，禁止使用 `any`；所有 API 回應型別對齊後端 Schema，集中定義於 `apps/web/src/api/types.ts`。
- **領域命名**：統一使用 `vessel`, `station`, `detection`, `correlation`, `event`, `quarantine`，避免無意義命名（如 `data1`, `temp`, `handler2`）。
- **語言與註解**：介面與文件使用台灣繁體中文；程式碼識別字可用英文，註解以繁體中文說明「為什麼」（包含經驗值來源），不複述程式動作。
- **Git Commit**：使用英文祈使句，依里程碑分段提交（例：`feat: M1 ingestion pipeline with dedupe and quality report`）。

## 4. 專案邊界與交付檢查

- **資料與內容純淨**：全 repo（程式碼、文件、註解、種子資料、commit）不得包含任何真實組織／公司名稱、個人背景資訊、密鑰或本機絕對路徑；所有評估與儀表板數據標示為合成資料。
- **本機交付**：禁止執行 `git push`、建立遠端 repo 或雲端部署，完成後停在本機並回報。
- **必備專案檔案**：
  - `LICENSE`：MIT License（Copyright: Cosmo Chang）
  - `.gitignore`：排除 `.env`、資料庫檔、`node_modules`、建置產物
  - `.env.example`：範本環境變數（不含真實密鑰）
  - `.github/workflows/ci.yml`：執行後端 `pytest`、前端 typecheck/build、`docker compose build`
- **完工前掃描**：交付前全文搜尋確認無違規名稱、密鑰與本機絕對路徑。

## 5. 測試、指令與回報格式

### 必備測試涵蓋
- **後端（pytest）**：去重冪等、時間校正、品質報告對帳、關聯信心計算、`dark_target` / `ais_gap` 事件產生。
- **模擬器**：相同種子執行兩次，輸出雜湊完全一致。
- **前端**：typecheck 與 build 通過；地圖與事件處置流程具備 smoke test 或驗證紀錄。

### 標準指令（須與 README 保持一致）
```bash
docker compose up --build                                  # 一鍵啟動完整系統
docker compose run --rm api pytest                         # 執行後端測試
docker compose run --rm api python -m simulator --seed 42  # 產生合成資料
docker compose run --rm api python -m eval.run             # 執行評估報告
```

### 回報格式
每個里程碑或任務完成時，以繁體中文回報，依序包含：
1. **完成範圍**：對應的里程碑與 `docs/SPEC.md` 章節。
2. **驗證結果**：實際執行的指令與結果；失敗或略過的項目須明示原因。
3. **規格衝突與差異**：`docs/SPEC.md` 與本檔的衝突，以及品質報告與 ground truth 的對帳差異；無則寫「無」。
4. **交付前掃描**：違規名稱、密鑰與本機絕對路徑的掃描結果。
5. **未完成事項**：待使用者決定或後續里程碑處理的項目。
