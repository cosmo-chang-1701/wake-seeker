# Harbor Signal Platform

本機可執行的海事感測資料平台。目標是將模擬感測站回傳的原始訊號，經保存、清洗、正規化、品質檢核與跨來源關聯，轉換為態勢地圖與事件工作台。

**本專案的所有資料皆為合成資料**，不代表任何真實船舶、感測站或事件。

## 目前狀態

已完成里程碑 M1 與 M2：

- 模擬器：以固定亂數種子產生 24 小時合成批次（含異常注入）與 ground truth 對帳檔。
- 管線：Landing、Normalize、Dedupe & Validate、Enrich & Correlate、Serve 五個階段；不合格資料移入 `quarantine`。
- 事件：`dark_target`、`ais_gap`、`implausible_jump` 候選事件（系統只提出候選，不自動處置），以及規則式分類器與推論紀錄。
- 品質報告：以命令列輸出，並與 ground truth 對帳。
- 評估腳本：以多個種子量測事件偵測的 precision 與 recall。
- `api`：HTTP 介面仍只有 `GET /healthz`，REST API 屬 M3。
- `web`：只有顯示平台名稱與說明文字的頁面，工作台尚未建置。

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

啟動後開啟 <http://localhost:8080>。如需改用其他 port，可設定 `WEB_PORT`：

```bash
WEB_PORT=9090 docker compose up --build
```

也可將 `.env.example` 複製為 `.env` 後修改其中的值。

`data/raw/` 與 `data/ground_truth/` 會掛載至 `api` 容器，模擬器寫出的批次與對帳檔可直接在本機查看。容器預設以 UID/GID `1000` 執行；若 `id -u` 的結果不是 1000，請在 `.env` 設定 `APP_UID` 與 `APP_GID`。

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

- `station_degraded` 事件。
- 跨越兩個批次檔的 AIS 空窗或候選事件。
- 批次結束時仍未恢復的 AIS 空窗。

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

其他事件一律為誤報（FP），包含落在 AIS 空窗 RF 上的 `dark_target`，以及同一單位的第二個事件；沒有對應事件的注入單位為漏報（FN）。`precision = TP / (TP + FP)`、`recall = TP / (TP + FN)`，分母為 0 時為 `null`。彙總值由各種子的筆數加總後計算。

### 通過條件

以下全部成立才通過：

- 三種事件的彙總 precision 與 recall 皆達門檻。
- `dark_target` 在每一個種子的 precision 與 recall 皆達門檻。
- 每個種子的每一筆現行事件都能經 `subject` 關聯與正規化紀錄追溯到原始訊息。

| 結束代碼 | 意義 |
|---|---|
| 0 | 通過 |
| 1 | 未達門檻（分母為 0 亦同） |
| 2 | 使用或處理錯誤 |

### 結果的解讀限制

- 評估資料全部為合成資料；注入的無 AIS 目標產生在遠離一般船舶活動的區域。這些結果不能用來推估真實資料上的表現。
- `ais_gap` 與 `implausible_jump` 的分數是迴歸檢查，不是準確度估計：注入的異常與正常行為差距很大。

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
npm --prefix apps/web run build
```

`docker compose run --rm api pytest` 已帶入 `TEST_DATABASE_URL`，會一併執行 PostgreSQL 案例。

## 授權

[MIT License](LICENSE)
