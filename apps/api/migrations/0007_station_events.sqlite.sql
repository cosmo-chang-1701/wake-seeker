-- 站台事件：以站台心跳為關聯依據且沒有座標，故放寬關聯種類與座標限制並記錄站台。
-- SQLite 無法修改限制條件，只能重建資料表。必須先備份、刪除，再以原名稱建立：
-- 改用新表改名的作法，外鍵違規計數不會歸零，提交時會失敗。
-- 外鍵檢查延到提交時，讓參照端資料列 (含不可刪改的稽核紀錄) 原封不動。
PRAGMA defer_foreign_keys = ON;

CREATE TEMPORARY TABLE correlations_backup AS SELECT * FROM correlations;
DROP TABLE correlations;
CREATE TABLE correlations (
    correlation_id TEXT NOT NULL PRIMARY KEY,
    batch_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('rf_ais', 'ais_track', 'station_heartbeat')),
    anchor_raw_id TEXT NOT NULL REFERENCES normalized_messages (raw_id),
    matched_raw_id TEXT REFERENCES normalized_messages (raw_id),
    mmsi TEXT,
    status TEXT NOT NULL CHECK (status IN ('matched', 'unmatched')),
    candidate_count INTEGER NOT NULL,
    time_delta_ms BIGINT,
    distance_m DOUBLE PRECISION,
    gate_m DOUBLE PRECISION,
    confidence DOUBLE PRECISION,
    confidence_level TEXT CHECK (confidence_level IN ('high', 'medium', 'low')),
    components_json TEXT NOT NULL,
    fingerprint_mmsi TEXT,
    fingerprint_support INTEGER NOT NULL,
    fingerprint_share DOUBLE PRECISION,
    is_current INTEGER NOT NULL CHECK (is_current IN (0, 1)),
    UNIQUE (kind, anchor_raw_id)
);
INSERT INTO correlations (
    correlation_id, batch_id, kind, anchor_raw_id, matched_raw_id, mmsi, status,
    candidate_count, time_delta_ms, distance_m, gate_m, confidence, confidence_level,
    components_json, fingerprint_mmsi, fingerprint_support, fingerprint_share, is_current
)
SELECT
    correlation_id, batch_id, kind, anchor_raw_id, matched_raw_id, mmsi, status,
    candidate_count, time_delta_ms, distance_m, gate_m, confidence, confidence_level,
    components_json, fingerprint_mmsi, fingerprint_support, fingerprint_share, is_current
FROM correlations_backup;
DROP TABLE correlations_backup;
CREATE INDEX correlations_batch ON correlations (batch_id, kind);

CREATE TEMPORARY TABLE events_backup AS SELECT * FROM events;
DROP TABLE events;
CREATE TABLE events (
    event_id TEXT NOT NULL PRIMARY KEY,
    batch_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (
        event_type IN ('dark_target', 'ais_gap', 'implausible_jump', 'station_degraded')
    ),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'confirmed', 'false_positive', 'monitoring')
    ),
    anchor_raw_id TEXT NOT NULL REFERENCES normalized_messages (raw_id),
    mmsi TEXT,
    started_at TEXT NOT NULL,
    started_at_ms BIGINT NOT NULL,
    ended_at TEXT NOT NULL,
    ended_at_ms BIGINT NOT NULL,
    lat DOUBLE PRECISION,
    lon DOUBLE PRECISION,
    position_uncertainty_m DOUBLE PRECISION,
    confidence DOUBLE PRECISION,
    details_json TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    is_current INTEGER NOT NULL CHECK (is_current IN (0, 1)),
    station_id TEXT,
    UNIQUE (event_type, anchor_raw_id)
);
INSERT INTO events (
    event_id, batch_id, event_type, status, anchor_raw_id, mmsi, started_at, started_at_ms,
    ended_at, ended_at_ms, lat, lon, position_uncertainty_m, confidence, details_json,
    detected_at, is_current
)
SELECT
    event_id, batch_id, event_type, status, anchor_raw_id, mmsi, started_at, started_at_ms,
    ended_at, ended_at_ms, lat, lon, position_uncertainty_m, confidence, details_json,
    detected_at, is_current
FROM events_backup;
DROP TABLE events_backup;
CREATE INDEX events_batch ON events (batch_id, event_type);
CREATE INDEX events_status ON events (status, event_type);
