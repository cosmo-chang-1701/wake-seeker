-- 航跡系譜稽核紀錄不可竄改：以敘述層級 trigger 一併擋下 TRUNCATE。
CREATE FUNCTION reject_track_lineage_events_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'track_lineage_events 僅允許新增';
END;
$$;

CREATE TRIGGER track_lineage_events_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON track_lineage_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_track_lineage_events_change();
