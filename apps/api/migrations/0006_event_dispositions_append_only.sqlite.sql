-- 稽核紀錄不可竄改：SQLite 僅有資料列層級 trigger，且沒有 TRUNCATE。
CREATE TRIGGER event_dispositions_no_update BEFORE UPDATE ON event_dispositions
BEGIN
    SELECT RAISE(ABORT, 'event_dispositions 僅允許新增');
END;

CREATE TRIGGER event_dispositions_no_delete BEFORE DELETE ON event_dispositions
BEGIN
    SELECT RAISE(ABORT, 'event_dispositions 僅允許新增');
END;
