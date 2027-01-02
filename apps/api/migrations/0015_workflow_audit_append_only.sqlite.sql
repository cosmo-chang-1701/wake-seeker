-- 工作流稽核紀錄不可竄改：SQLite 僅有資料列層級 trigger，且沒有 TRUNCATE。
CREATE TRIGGER workflow_audit_log_no_update BEFORE UPDATE ON workflow_audit_log
BEGIN
    SELECT RAISE(ABORT, 'workflow_audit_log 僅允許新增');
END;

CREATE TRIGGER workflow_audit_log_no_delete BEFORE DELETE ON workflow_audit_log
BEGIN
    SELECT RAISE(ABORT, 'workflow_audit_log 僅允許新增');
END;
