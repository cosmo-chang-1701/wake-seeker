-- 稽核紀錄不可竄改：以敘述層級 trigger 一併擋下 TRUNCATE。
CREATE FUNCTION reject_event_dispositions_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'event_dispositions 僅允許新增';
END;
$$;

CREATE TRIGGER event_dispositions_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON event_dispositions
    FOR EACH STATEMENT EXECUTE FUNCTION reject_event_dispositions_change();
