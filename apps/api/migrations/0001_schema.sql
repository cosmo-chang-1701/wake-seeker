-- 兩種方言共用的資料表。時間以固定格式文字保存（字典序即時間序），*_ms 為 epoch 毫秒。

CREATE TABLE ingest_batches (
    batch_id TEXT NOT NULL PRIMARY KEY,
    content_sha256 TEXT NOT NULL UNIQUE,
    source_name TEXT NOT NULL,
    message_count INTEGER NOT NULL,
    landed_at TEXT NOT NULL
);

CREATE TABLE raw_messages (
    raw_id TEXT NOT NULL PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES ingest_batches (batch_id),
    seq INTEGER NOT NULL,
    source TEXT NOT NULL,
    received_at TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    payload TEXT NOT NULL,
    landed_at TEXT NOT NULL,
    UNIQUE (batch_id, seq)
);
CREATE INDEX raw_messages_source_hash ON raw_messages (source, content_hash);

CREATE TABLE normalized_messages (
    raw_id TEXT NOT NULL PRIMARY KEY REFERENCES raw_messages (raw_id),
    batch_id TEXT NOT NULL,
    source TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    station_id TEXT,
    reported_time TEXT,
    event_time TEXT,
    event_time_ms BIGINT,
    clock_offset_ms BIGINT NOT NULL DEFAULT 0,
    clock_heartbeat_raw_id TEXT,
    arrival_lag_ms BIGINT,
    late_arrival INTEGER NOT NULL CHECK (late_arrival IN (0, 1)),
    format_normalized INTEGER NOT NULL CHECK (format_normalized IN (0, 1)),
    fields_json TEXT NOT NULL,
    normalize_error TEXT
);
CREATE INDEX normalized_messages_batch ON normalized_messages (batch_id);

CREATE TABLE deduped_messages (
    source TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    raw_id TEXT NOT NULL UNIQUE REFERENCES raw_messages (raw_id),
    batch_id TEXT NOT NULL,
    validation_status TEXT NOT NULL CHECK (validation_status IN ('valid', 'quarantined')),
    PRIMARY KEY (source, content_hash)
);
CREATE INDEX deduped_messages_batch ON deduped_messages (batch_id);

CREATE TABLE ais_positions (
    raw_id TEXT NOT NULL PRIMARY KEY REFERENCES raw_messages (raw_id),
    batch_id TEXT NOT NULL,
    mmsi TEXT NOT NULL,
    station_id TEXT NOT NULL,
    event_time TEXT NOT NULL,
    event_time_ms BIGINT NOT NULL,
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    sog DOUBLE PRECISION NOT NULL,
    cog DOUBLE PRECISION NOT NULL,
    ship_type TEXT NOT NULL,
    clock_offset_ms BIGINT NOT NULL,
    late_arrival INTEGER NOT NULL CHECK (late_arrival IN (0, 1))
);
CREATE INDEX ais_positions_vessel_time ON ais_positions (mmsi, event_time_ms);
CREATE INDEX ais_positions_time ON ais_positions (event_time_ms);

CREATE TABLE rf_detections (
    raw_id TEXT NOT NULL PRIMARY KEY REFERENCES raw_messages (raw_id),
    batch_id TEXT NOT NULL,
    detection_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    event_time TEXT NOT NULL,
    event_time_ms BIGINT NOT NULL,
    freq_mhz DOUBLE PRECISION NOT NULL,
    signal_strength_dbm DOUBLE PRECISION NOT NULL,
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    position_uncertainty_m DOUBLE PRECISION NOT NULL,
    fingerprint_id TEXT,
    clock_offset_ms BIGINT NOT NULL,
    late_arrival INTEGER NOT NULL CHECK (late_arrival IN (0, 1))
);
CREATE INDEX rf_detections_time ON rf_detections (event_time_ms);
CREATE INDEX rf_detections_detection ON rf_detections (detection_id);

CREATE TABLE station_heartbeats (
    raw_id TEXT NOT NULL PRIMARY KEY REFERENCES raw_messages (raw_id),
    batch_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    event_time TEXT NOT NULL,
    event_time_ms BIGINT NOT NULL,
    status TEXT NOT NULL,
    reported_clock_offset_ms BIGINT NOT NULL,
    buffered_records BIGINT NOT NULL,
    clock_offset_ms BIGINT NOT NULL,
    late_arrival INTEGER NOT NULL CHECK (late_arrival IN (0, 1))
);
CREATE INDEX station_heartbeats_station_time ON station_heartbeats (station_id, event_time_ms);

CREATE TABLE quarantine (
    raw_id TEXT NOT NULL PRIMARY KEY REFERENCES raw_messages (raw_id),
    batch_id TEXT NOT NULL,
    source TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    quarantined_at TEXT NOT NULL
);
CREATE INDEX quarantine_batch ON quarantine (batch_id);

CREATE TABLE quarantine_reasons (
    raw_id TEXT NOT NULL REFERENCES quarantine (raw_id),
    reason TEXT NOT NULL,
    field TEXT NOT NULL,
    PRIMARY KEY (raw_id, reason, field)
);

CREATE TABLE pipeline_runs (
    run_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    run_seq BIGINT NOT NULL,
    batch_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('success', 'failed')),
    input_count INTEGER NOT NULL,
    output_count INTEGER NOT NULL,
    new_count INTEGER NOT NULL,
    duration_ms BIGINT NOT NULL,
    error TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    PRIMARY KEY (run_id, stage)
);
