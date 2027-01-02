# Harbor Signal Platform

[![CI](https://github.com/cosmo-chang-1701/wake-seeker/actions/workflows/ci.yml/badge.svg)](https://github.com/cosmo-chang-1701/wake-seeker/actions/workflows/ci.yml)

本機可執行的海事感測資料平台，將模擬感測站回傳的原始訊號經保存、清洗、正規化、品質檢核與跨來源關聯，轉換為態勢地圖與事件工作台。

本 repository 名稱為 `wake-seeker`，產品名稱為 Harbor Signal Platform。**本專案的所有資料皆為合成資料**，不代表任何真實船舶、感測站或事件；船舶 MMSI 一律以 `999` 開頭（見 [apps/simulator/settings.py](apps/simulator/settings.py)）。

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

## 核心功能

已完成里程碑 M1 至 M4，完整需求與驗收標準見 [docs/SPEC.md](docs/SPEC.md)：

- **固定種子模擬器**：產生 24 小時合成感測批次（含異常注入）與獨立的 ground truth 對帳檔。
- **五階段管線與隔離**：依序執行 Landing、Normalize、Dedupe & Validate、Enrich & Correlate、Serve；不合格資料移入 `quarantine` 並記錄原因，原始資料只增不改、全流程冪等。
- **候選事件與證據追溯**：提出 `dark_target`、`ais_gap`、`implausible_jump`、`station_degraded` 四類候選事件（不自動處置），皆可追溯至原始訊息原文。
- **規則式分類與評估**：內建規則式基線分類器與品質報告對帳，並提供多種子評估腳本量測 precision 與 recall。

工作台包含五個頁面（詳細說明見[工作台細節](docs/architecture.md#工作台)與[處置與稽核](docs/api-reference.md#處置與稽核)）：

- **態勢總覽**（`#/overview`）：監測船舶、待確認事件、感測站健康與資料品質分數，以及 24 小時事件趨勢圖。
- **態勢地圖**（`#/map`）：顯示船舶位置與軌跡、RF 偵測點、事件與不確定範圍圈，支援圖層開關與地圖處置。
- **事件清單**（`#/events`）：依類型與狀態篩選、每頁 200 筆，檢視判定依據、證據鏈、軌跡片段與含證據快照的稽核紀錄；`#/events?status=<狀態>` 直接開啟該狀態的清單（總覽的「待確認事件」指標使用此網址）。
- **資料管線**（`#/pipeline`）：檢視批次與各階段筆數耗時、對帳報告、`quarantine` 隔離資料，並支援單階段重跑。
- **系統狀態**（`#/system`）：檢視感測站心跳與時鐘偏移、模型推論統計及單批次事件偵測評估報告。

## 快速開始

需要 Git 與 Docker Compose v2（`docker compose` 指令）。

```bash
git clone https://github.com/cosmo-chang-1701/wake-seeker.git
cd wake-seeker

docker compose up --build                                  # 一鍵啟動完整系統
docker compose run --rm api pytest                         # 執行後端測試
docker compose run --rm api python -m simulator --seed 42  # 產生合成資料
docker compose run --rm api python -m eval.run             # 執行評估報告
```

啟動後開啟 <http://localhost:8080>（首頁為態勢總覽）。空資料庫啟動時會自動載入種子 `42` 的示範用合成資料；系統無登入機制，預設僅綁定本機連線。

- 手動匯入批次（對應資料管線頁提示）：請參閱[匯入自己的批次](docs/installation-and-operations.md#匯入自己的批次)。
- 進階設定、區網開放、資料庫帳號、升級既有資料庫與非 Docker 執行：請參閱[安裝、部署與維運指南](docs/installation-and-operations.md)。

## 文件導覽

| 文件 | 說明 |
|---|---|
| [docs/SPEC.md](docs/SPEC.md) | 系統規格書（M1–M4 需求與驗收標準） |
| [docs/architecture.md](docs/architecture.md) | 系統架構、資料流圖、技術組成、設計決策、工作台明細與目錄結構 |
| [docs/installation-and-operations.md](docs/installation-and-operations.md) | 安裝設定、網路與容器隔離、資料庫帳號、升級與手動匯入 |
| [docs/api-reference.md](docs/api-reference.md) | REST API 端點、OpenAPI、錯誤碼、處置稽核與 API 指標 |
| [docs/pipeline-and-evaluation.md](docs/pipeline-and-evaluation.md) | 管線 CLI、對帳指標、判定規則與事件偵測評估 |
| [docs/limitations-and-ci.md](docs/limitations-and-ci.md) | 已知限制、持續整合、Dependabot、固定版本更新與第三方授權 |

## 授權

本 repository 自行撰寫的程式碼與文件以 [MIT License](LICENSE) 授權。MIT 不涵蓋的第三方資料、服務與套件見[第三方授權](docs/limitations-and-ci.md#第三方授權)。
