-- 原始資料不可變：以敘述層級 trigger 一併擋下 TRUNCATE。
CREATE FUNCTION reject_raw_messages_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'raw_messages 僅允許新增';
END;
$$;

CREATE TRIGGER raw_messages_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON raw_messages
    FOR EACH STATEMENT EXECUTE FUNCTION reject_raw_messages_change();
