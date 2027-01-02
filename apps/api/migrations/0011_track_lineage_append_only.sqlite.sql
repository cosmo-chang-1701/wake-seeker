-- 航跡系譜稽核紀錄不可竄改：SQLite 僅有資料列層級 trigger，且沒有 TRUNCATE。
CREATE TRIGGER track_lineage_events_no_update BEFORE UPDATE ON track_lineage_events
BEGIN
    SELECT RAISE(ABORT, 'track_lineage_events 僅允許新增');
END;

CREATE TRIGGER track_lineage_events_no_delete BEFORE DELETE ON track_lineage_events
BEGIN
    SELECT RAISE(ABORT, 'track_lineage_events 僅允許新增');
END;
