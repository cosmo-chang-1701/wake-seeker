-- 服務層資料表：船舶最新位置、推論紀錄與候選事件。兩種方言共用。
-- 型別表的列在重跑時可能被移入隔離區，故一律只參照 normalized_messages。

CREATE TABLE vessels (
    mmsi TEXT NOT NULL PRIMARY KEY,
    ship_type TEXT NOT NULL,
    last_raw_id TEXT NOT NULL REFERENCES normalized_messages (raw_id),
    batch_id TEXT NOT NULL,
    last_event_time TEXT NOT NULL,
    last_event_time_ms BIGINT NOT NULL,
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    sog DOUBLE PRECISION NOT NULL,
    cog DOUBLE PRECISION NOT NULL
);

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
    UNIQUE (raw_id, model_name, model_version, feature_version, features_hash)
);
CREATE INDEX inference_records_batch ON inference_records (batch_id);

-- station_degraded 僅先納入限制條件，讓後續里程碑不需再改結構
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
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    position_uncertainty_m DOUBLE PRECISION,
    confidence DOUBLE PRECISION,
    details_json TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    is_current INTEGER NOT NULL CHECK (is_current IN (0, 1)),
    UNIQUE (event_type, anchor_raw_id)
);
CREATE INDEX events_batch ON events (batch_id, event_type);
CREATE INDEX events_status ON events (status, event_type);

CREATE TABLE event_correlations (
    event_id TEXT NOT NULL REFERENCES events (event_id),
    correlation_id TEXT NOT NULL REFERENCES correlations (correlation_id),
    role TEXT NOT NULL CHECK (role IN ('subject', 'evidence')),
    PRIMARY KEY (event_id, correlation_id)
);
