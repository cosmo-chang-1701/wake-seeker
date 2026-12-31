-- 規格要求每次推論都寫入紀錄，故唯一鍵由特徵內容雜湊改為逐次遞增的序號。
-- SQLite 無法修改限制條件，只能重建資料表：備份、刪除，再以原名稱建立。
-- 沒有其他資料表參照 inference_records，不需延後外鍵檢查。

CREATE TEMPORARY TABLE inference_records_backup AS SELECT * FROM inference_records;
DROP TABLE inference_records;
CREATE TABLE inference_records (
    inference_id TEXT NOT NULL PRIMARY KEY,
    batch_id TEXT NOT NULL,
    raw_id TEXT NOT NULL REFERENCES normalized_messages (raw_id),
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    feature_version TEXT NOT NULL,
    features_hash TEXT NOT NULL,
    label TEXT NOT NULL CHECK (label IN ('known_vessel', 'unknown_target', 'noise')),
    probabilities_json TEXT NOT NULL,
    duration_ms DOUBLE PRECISION NOT NULL,
    inferred_at TEXT NOT NULL,
    inference_seq INTEGER NOT NULL,
    CONSTRAINT inference_records_seq_key
    UNIQUE (raw_id, model_name, model_version, feature_version, inference_seq)
);
-- 舊資料庫中同一偵測可能因特徵內容改變而有多筆，依推論時間編號
INSERT INTO inference_records (
    inference_id, batch_id, raw_id, model_name, model_version, feature_version,
    features_hash, label, probabilities_json, duration_ms, inferred_at, inference_seq
)
SELECT
    inference_id, batch_id, raw_id, model_name, model_version, feature_version,
    features_hash, label, probabilities_json, duration_ms, inferred_at,
    ROW_NUMBER() OVER (
        PARTITION BY raw_id, model_name, model_version, feature_version
        ORDER BY inferred_at, inference_id
    )
FROM inference_records_backup;
DROP TABLE inference_records_backup;
CREATE INDEX inference_records_batch ON inference_records (batch_id);
