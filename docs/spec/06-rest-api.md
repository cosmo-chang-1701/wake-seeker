## 6. REST API 規格

回應格式統一為 JSON；錯誤格式統一為 `{"error": {"code": "...", "message": "..."}}`。

| Method & Path | 說明 |
|---|---|
| `GET /healthz` | 健康檢查 |
| `POST /api/ingest/batch` | 匯入原始訊息批次，回傳 `batch_id` |
| `POST /api/pipeline/run` | 執行管線（可指定階段），回傳 `run_id` |
| `GET /api/pipeline/runs` | 查詢管線執行紀錄與各階段筆數 |
| `GET /api/quality/report?batch_id=` | 查詢批次資料品質報告與對帳結果 |
| `GET /api/vessels` | 查詢船舶清單與最新位置 |
| `GET /api/vessels/{mmsi}/track?from=&to=` | 查詢船舶軌跡（含品質標記） |
| `GET /api/events?status=&type=` | 查詢事件清單 |
| `POST /api/events/{id}/disposition` | 寫入事件處置與稽核紀錄 |
| `GET /api/stations` | 查詢感測站狀態與心跳 |
| `GET /api/models` | 查詢模型版本與推論統計 |
| `GET /api/dashboard/summary` | 查詢即時計算之總覽指標 |
