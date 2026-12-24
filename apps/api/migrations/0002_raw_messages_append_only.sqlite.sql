-- 原始資料不可變：SQLite 僅有資料列層級 trigger，且沒有 TRUNCATE。
CREATE TRIGGER raw_messages_no_update BEFORE UPDATE ON raw_messages
BEGIN
    SELECT RAISE(ABORT, 'raw_messages 僅允許新增');
END;

CREATE TRIGGER raw_messages_no_delete BEFORE DELETE ON raw_messages
BEGIN
    SELECT RAISE(ABORT, 'raw_messages 僅允許新增');
END;
