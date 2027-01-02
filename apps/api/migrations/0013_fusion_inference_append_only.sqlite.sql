-- 融合推論稽核紀錄不可竄改：SQLite 僅有資料列層級 trigger，且沒有 TRUNCATE。
CREATE TRIGGER fusion_inference_records_no_update BEFORE UPDATE ON fusion_inference_records
BEGIN
    SELECT RAISE(ABORT, 'fusion_inference_records 僅允許新增');
END;

CREATE TRIGGER fusion_inference_records_no_delete BEFORE DELETE ON fusion_inference_records
BEGIN
    SELECT RAISE(ABORT, 'fusion_inference_records 僅允許新增');
END;
