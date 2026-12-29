-- 保存處置當下的事件證據。兩種方言共用。
-- 管線重跑會覆寫事件欄位與關聯，沒有快照就無法得知操作員當時依據什麼判斷。
-- NULL 表示升級前寫入的紀錄：稽核表僅允許新增，且事後回填的內容並非當時所見。

ALTER TABLE event_dispositions ADD COLUMN evidence_json TEXT;
