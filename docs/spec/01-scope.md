## 1. 系統定位與範圍

> **歷史基線聲明**：本文件為 v1（M1–M4）凍結規格，保留原條文供歷史追溯；現行 M1–M8 實作請參閱 [升級進度紀錄](../upgrade-progress.md) 與對應現行文件。
> **演進摘要**：現行實作已涵蓋真實 AIS 來源轉接器（Digitraffic／Open Waters／BarentsWatch）、`WS /api/ws/events` 即時推送與 `X-Actor-Role` 輕量 RBAC（詳見 [系統架構](../architecture.md)、[已知限制與持續整合](../limitations-and-ci.md)）。

本機可執行的海事感測資料平台（全合成資料）：將模擬感測站回傳的原始訊號經由保存、清洗、正規化、品質檢核與跨來源關聯，轉換為態勢地圖與事件工作台，全流程可追溯、冪等且可重跑。

### v1 明確排除（Out-of-Scope）
- 外部串接：真實感測器、衛星、AIS 供應商、外部 API（系統必須免 API key 離線/本機運行）。
- 基礎設施：即時串流（Kafka / WebSocket）、Kubernetes、雲端部署、GPU 排程、公開 image 發布、向量資料庫。
- 應用與模型：帳號權限系統（以 demo 角色下拉選單模擬）、深度學習模型訓練（以規則式基線搭配可替換介面實作）。
