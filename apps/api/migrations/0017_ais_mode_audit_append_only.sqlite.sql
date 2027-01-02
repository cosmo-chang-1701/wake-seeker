-- AIS 模式切換稽核紀錄不可竄改：SQLite 僅有資料列層級 trigger，且沒有 TRUNCATE。
CREATE TRIGGER ais_mode_audit_log_no_update BEFORE UPDATE ON ais_mode_audit_log
BEGIN
    SELECT RAISE(ABORT, 'ais_mode_audit_log 僅允許新增');
END;

CREATE TRIGGER ais_mode_audit_log_no_delete BEFORE DELETE ON ais_mode_audit_log
BEGIN
    SELECT RAISE(ABORT, 'ais_mode_audit_log 僅允許新增');
END;
