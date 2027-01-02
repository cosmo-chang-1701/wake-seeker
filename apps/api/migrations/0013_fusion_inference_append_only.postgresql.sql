-- 融合推論稽核紀錄不可竄改：以敘述層級 trigger 一併擋下 TRUNCATE。
CREATE FUNCTION reject_fusion_inference_records_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'fusion_inference_records 僅允許新增';
END;
$$;

CREATE TRIGGER fusion_inference_records_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON fusion_inference_records
    FOR EACH STATEMENT EXECUTE FUNCTION reject_fusion_inference_records_change();
