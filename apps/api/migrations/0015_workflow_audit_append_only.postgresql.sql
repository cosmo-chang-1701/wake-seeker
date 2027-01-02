-- 工作流稽核紀錄不可竄改：以敘述層級 trigger 一併擋下 TRUNCATE。
CREATE FUNCTION reject_workflow_audit_log_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'workflow_audit_log 僅允許新增';
END;
$$;

CREATE TRIGGER workflow_audit_log_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON workflow_audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION reject_workflow_audit_log_change();
