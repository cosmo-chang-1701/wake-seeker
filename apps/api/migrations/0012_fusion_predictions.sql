-- M6 融合特徵、推論稽核、短期軌跡預測與異常候選資料表（雙重方言相容：SQLite 與 PostgreSQL 共用）。

CREATE TABLE fusion_feature_records (
    feature_record_id TEXT NOT NULL PRIMARY KEY,
    track_id TEXT,
    mmsi TEXT,
    feature_version TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('full', 'ais_only')),
    data_mode TEXT NOT NULL CHECK (data_mode IN ('synthetic', 'live')),
    rf_available INTEGER NOT NULL CHECK (rf_available IN (0, 1)),
    rf_missing DOUBLE PRECISION NOT NULL,
    source TEXT NOT NULL,
    station TEXT,
    position_at TEXT NOT NULL,
    age_s DOUBLE PRECISION,
    features_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX fusion_feature_records_mmsi_time ON fusion_feature_records (mmsi, position_at);
CREATE INDEX fusion_feature_records_mode_time ON fusion_feature_records (mode, created_at);

CREATE TABLE fusion_inference_records (
    inference_id TEXT NOT NULL PRIMARY KEY,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    feature_version TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('full', 'ais_only')),
    data_mode TEXT NOT NULL CHECK (data_mode IN ('synthetic', 'live')),
    rf_available INTEGER NOT NULL CHECK (rf_available IN (0, 1)),
    source TEXT NOT NULL,
    station TEXT,
    position_at TEXT NOT NULL,
    age_s DOUBLE PRECISION,
    input_hash TEXT NOT NULL,
    risk_score DOUBLE PRECISION NOT NULL,
    risk_level TEXT NOT NULL CHECK (risk_level IN ('low', 'medium', 'high')),
    threshold_used DOUBLE PRECISION NOT NULL,
    confidence DOUBLE PRECISION NOT NULL,
    performance_claim_allowed INTEGER NOT NULL CHECK (performance_claim_allowed IN (0, 1)),
    explanation_json TEXT NOT NULL,
    inferred_at TEXT NOT NULL
);
CREATE INDEX fusion_inference_records_inferred_at ON fusion_inference_records (inferred_at);
CREATE INDEX fusion_inference_records_input_hash ON fusion_inference_records (input_hash);

CREATE TABLE fusion_predictions (
    prediction_id TEXT NOT NULL PRIMARY KEY,
    track_id TEXT,
    mmsi TEXT,
    horizon_s INTEGER NOT NULL,
    predicted_lat DOUBLE PRECISION NOT NULL,
    predicted_lon DOUBLE PRECISION NOT NULL,
    semi_major_m DOUBLE PRECISION NOT NULL,
    semi_minor_m DOUBLE PRECISION NOT NULL,
    bearing_deg DOUBLE PRECISION NOT NULL,
    is_coasting INTEGER NOT NULL CHECK (is_coasting IN (0, 1)),
    source TEXT NOT NULL,
    station TEXT,
    position_at TEXT NOT NULL,
    age_s DOUBLE PRECISION,
    created_at TEXT NOT NULL
);
CREATE INDEX fusion_predictions_track_time ON fusion_predictions (track_id, created_at);
CREATE INDEX fusion_predictions_mmsi_time ON fusion_predictions (mmsi, created_at);

CREATE TABLE fusion_anomalies (
    anomaly_id TEXT NOT NULL PRIMARY KEY,
    anomaly_type TEXT NOT NULL CHECK (
        anomaly_type IN (
            'ais_gap',
            'abnormal_dwell',
            'sudden_speed_drop',
            'loitering',
            'rendezvous'
        )
    ),
    mmsi TEXT,
    secondary_mmsi TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    score DOUBLE PRECISION NOT NULL,
    details_json TEXT NOT NULL,
    source TEXT NOT NULL,
    station TEXT,
    position_at TEXT NOT NULL,
    age_s DOUBLE PRECISION,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('synthetic', 'live')),
    created_at TEXT NOT NULL
);
CREATE INDEX fusion_anomalies_type_time ON fusion_anomalies (anomaly_type, started_at);
CREATE INDEX fusion_anomalies_mmsi_time ON fusion_anomalies (mmsi, started_at);
