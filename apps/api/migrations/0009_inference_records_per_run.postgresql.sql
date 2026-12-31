-- 規格要求每次推論都寫入紀錄，故唯一鍵由特徵內容雜湊改為逐次遞增的序號。
-- 原地修改而不重建資料表，既有的執行期角色授權才會保留。

ALTER TABLE inference_records ADD COLUMN inference_seq INTEGER;

-- 舊資料庫中同一偵測可能因特徵內容改變而有多筆，依推論時間編號
UPDATE inference_records AS target SET inference_seq = ranked.inference_seq
FROM (
    SELECT inference_id, ROW_NUMBER() OVER (
        PARTITION BY raw_id, model_name, model_version, feature_version
        ORDER BY inferred_at, inference_id
    ) AS inference_seq
    FROM inference_records
) AS ranked
WHERE target.inference_id = ranked.inference_id;

ALTER TABLE inference_records ALTER COLUMN inference_seq SET NOT NULL;

-- 舊限制未命名，此為 PostgreSQL 截斷至 63 位元組的自動名稱。
-- 刻意不加 IF EXISTS：名稱不符時須失敗回滾，不可留下舊限制
ALTER TABLE inference_records
    DROP CONSTRAINT inference_records_raw_id_model_name_model_version_feature_v_key;
ALTER TABLE inference_records
    ADD CONSTRAINT inference_records_seq_key
    UNIQUE (raw_id, model_name, model_version, feature_version, inference_seq);
