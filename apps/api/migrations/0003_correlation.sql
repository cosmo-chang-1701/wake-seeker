-- 衍生特徵、RF 與 AIS 關聯、特徵向量。兩種方言共用。
-- 型別表的列在重跑時可能被移入隔離區，故一律只參照 normalized_messages。

CREATE TABLE ais_enrichments (
    raw_id TEXT NOT NULL PRIMARY KEY REFERENCES normalized_messages (raw_id),
    batch_id TEXT NOT NULL,
    prev_raw_id TEXT,
    elapsed_ms BIGINT,
    distance_m DOUBLE PRECISION,
    implied_speed_kn DOUBLE PRECISION,
    distance_to_shore_m DOUBLE PRECISION NOT NULL,
    is_gap INTEGER NOT NULL CHECK (is_gap IN (0, 1)),
    is_jump INTEGER NOT NULL CHECK (is_jump IN (0, 1)),
    segment_break INTEGER NOT NULL CHECK (segment_break IN (0, 1))
);
CREATE INDEX ais_enrichments_batch ON ais_enrichments (batch_id);

CREATE TABLE rf_enrichments (
    raw_id TEXT NOT NULL PRIMARY KEY REFERENCES normalized_messages (raw_id),
    batch_id TEXT NOT NULL,
    prev_raw_id TEXT,
    signal_delta_db DOUBLE PRECISION,
    distance_to_shore_m DOUBLE PRECISION NOT NULL
);
CREATE INDEX rf_enrichments_batch ON rf_enrichments (batch_id);

CREATE TABLE correlations (
    correlation_id TEXT NOT NULL PRIMARY KEY,
    batch_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('rf_ais', 'ais_track')),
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
CREATE INDEX correlations_batch ON correlations (batch_id, kind);

CREATE TABLE features (
    raw_id TEXT NOT NULL REFERENCES normalized_messages (raw_id),
    feature_version TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    vector_json TEXT NOT NULL,
    PRIMARY KEY (raw_id, feature_version)
);
CREATE INDEX features_batch ON features (batch_id);
