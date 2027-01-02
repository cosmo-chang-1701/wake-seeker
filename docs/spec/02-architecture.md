## 2. 技術架構與部署

> **歷史基線聲明**：本文件為 v1（M1–M4）凍結規格，保留原條文供歷史追溯；現行 M1–M8 實作請參閱 [升級進度紀錄](../upgrade-progress.md) 與對應現行文件。
> **演進摘要**：Docker Compose 現為 5 服務（`db`、`db-setup`、`api`、`demo-data`、`web`）、4 網路（`ingress`、`backend`、`data`、`egress`），`api` 健康檢查端點為 `GET /readyz`（詳見 [系統架構](../architecture.md)）。

### Monorepo 結構
- `apps/web`：React + Vite + TypeScript（strict mode）+ Tailwind CSS v4 + visx + Leaflet
- `apps/api`：Python 3.12 + FastAPI + Pydantic
- `apps/simulator`：Python 合成資料模擬器（固定亂數種子，確保確定性輸出）
- `data/ground_truth`：模擬器問題注入對帳檔
- `eval/`：評估腳本與報告輸出

### 資料庫與部署規範
- **資料庫**：PostgreSQL（Docker Compose 服務），以手寫 SQL migration 管理 schema，不引入 ORM；本機測試支援 SQLite 降級模式（SQL 需相容或明確區分）。
- **容器編排**：`docker compose up --build` 一鍵啟動 `web`、`api`、`db`。
  - `web`：多階段建置（Node build → nginx 靜態服務），nginx 將 `/api` 反向代理至 `api`；對外 port 預設 `8080`（可由 `.env` 的 `WEB_PORT` 覆寫）。
  - `api`：不直接對外暴露；提供 `GET /healthz`，待 healthcheck 通過後 `web` 才啟動。
  - 安全性與持久化：容器皆以非 root 使用者執行；資料庫使用 named volume。
- **地圖降級**：圖磚使用 OpenStreetMap；離線載入失敗時自動降級為座標格線背景並顯示提示，頁面不可崩潰。
