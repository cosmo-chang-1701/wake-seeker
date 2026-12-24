# Harbor Signal Platform

本機可執行的海事感測資料平台。目標是將模擬感測站回傳的原始訊號，經保存、清洗、正規化、品質檢核與跨來源關聯，轉換為態勢地圖與事件工作台。

**本專案的所有資料皆為合成資料**，不代表任何真實船舶、感測站或事件。

## 目前狀態

目前僅為專案骨架，尚未包含任何里程碑的業務邏輯：

- `api`：只提供 `GET /healthz`。
- `web`：只有顯示平台名稱與說明文字的頁面，工作台尚未建置。
- `db`：PostgreSQL 服務可啟動，尚無 schema，`api` 也尚未連線使用。
- 模擬器與評估腳本為占位程式（stub），只會顯示尚未實作的訊息，不產生資料或報告。

完整需求與里程碑見 [docs/SPEC.md](docs/SPEC.md)。

## 目錄結構

```text
apps/
  api/          FastAPI 服務、測試與 SQL migration 目錄
  simulator/    合成資料模擬器（stub）
  web/          React + Vite + TypeScript 前端
eval/           評估腳本（stub）
data/
  ground_truth/ 模擬器問題注入對帳檔（目前為空）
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

`data/ground_truth/` 會掛載至 `api` 容器，模擬器寫出的對帳檔可直接在本機查看。容器預設以 UID/GID `1000` 執行；若 `id -u` 的結果不是 1000，請在 `.env` 設定 `APP_UID` 與 `APP_GID`。

## 不使用 Docker 執行測試

需要 [uv](https://docs.astral.sh/uv/)（Python 3.12）與 Node.js（`^20.19.0` 或 `>=22.12.0`；容器與 CI 使用 24）。

```bash
# 後端測試
uv run --frozen pytest

# 模擬器與評估腳本
PYTHONPATH=.:apps uv run --frozen python -m simulator --seed 42
PYTHONPATH=.:apps uv run --frozen python -m eval.run

# 前端型別檢查與建置
npm --prefix apps/web ci
npm --prefix apps/web run typecheck
npm --prefix apps/web run build
```

## 授權

[MIT License](LICENSE)
