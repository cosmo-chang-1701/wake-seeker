-- M5 本體層與航跡模型（雙重方言相容：SQLite 與 PostgreSQL 共用）。
-- 所有新增於既有資料表的欄位皆允許 NULL 或具預設值，確保 M1–M4 向後相容。

ALTER TABLE vessels ADD COLUMN imo TEXT;
ALTER TABLE vessels ADD COLUMN name TEXT;
ALTER TABLE vessels ADD COLUMN flag TEXT;
ALTER TABLE vessels ADD COLUMN length_m DOUBLE PRECISION;
ALTER TABLE vessels ADD COLUMN beam_m DOUBLE PRECISION;
ALTER TABLE vessels ADD COLUMN schema_version INTEGER NOT NULL DEFAULT 1;

ALTER TABLE events ADD COLUMN track_id TEXT;

CREATE TABLE emitters (
    emitter_id TEXT NOT NULL PRIMARY KEY,
    fingerprint_id TEXT NOT NULL UNIQUE,
    freq_band_mhz TEXT,
    feature_version TEXT NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL
);

CREATE TABLE ontology_stations (
    station_id TEXT NOT NULL PRIMARY KEY,
    lat DOUBLE PRECISION,
    lon DOUBLE PRECISION,
    coverage_radius_m DOUBLE PRECISION,
    health TEXT NOT NULL CHECK (health IN ('healthy', 'degraded', 'offline')),
    source TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE detections (
    detection_id TEXT NOT NULL PRIMARY KEY,
    raw_id TEXT NOT NULL UNIQUE REFERENCES raw_messages (raw_id),
    source TEXT NOT NULL,
    station TEXT,
    position_at TEXT NOT NULL,
    position_at_ms BIGINT NOT NULL,
    received_at TEXT NOT NULL,
    age_s DOUBLE PRECISION,
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    sog DOUBLE PRECISION,
    cog DOUBLE PRECISION,
    confidence DOUBLE PRECISION,
    original_track_id TEXT,
    current_track_id TEXT,
    emitter_id TEXT REFERENCES emitters (emitter_id),
    mmsi TEXT,
    created_at TEXT NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX detections_current_track_time ON detections (current_track_id, position_at_ms);
CREATE INDEX detections_mmsi_time ON detections (mmsi, position_at_ms);
CREATE INDEX detections_emitter ON detections (emitter_id);

CREATE TABLE tracks (
    track_id TEXT NOT NULL PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('tentative', 'confirmed', 'coasting', 'closed')),
    vessel_mmsi TEXT REFERENCES vessels (mmsi),
    emitter_id TEXT REFERENCES emitters (emitter_id),
    last_lat DOUBLE PRECISION NOT NULL,
    last_lon DOUBLE PRECISION NOT NULL,
    last_sog DOUBLE PRECISION,
    last_cog DOUBLE PRECISION,
    last_position_at TEXT NOT NULL,
    last_position_at_ms BIGINT NOT NULL,
    last_source TEXT NOT NULL,
    last_station TEXT,
    last_age_s DOUBLE PRECISION,
    uncertainty_semi_major_m DOUBLE PRECISION NOT NULL,
    uncertainty_semi_minor_m DOUBLE PRECISION NOT NULL,
    uncertainty_bearing_deg DOUBLE PRECISION NOT NULL,
    confidence DOUBLE PRECISION NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    merged_into_track_id TEXT,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX tracks_status_time ON tracks (status, last_position_at_ms);
CREATE INDEX tracks_vessel_mmsi ON tracks (vessel_mmsi);

CREATE TABLE track_lineage_events (
    lineage_id TEXT NOT NULL PRIMARY KEY,
    event_kind TEXT NOT NULL CHECK (
        event_kind IN (
            'create',
            'status_change',
            'merge',
            'split',
            'close',
            'revert',
            'association_decision'
        )
    ),
    primary_track_id TEXT NOT NULL,
    secondary_track_id TEXT,
    detection_ids_json TEXT NOT NULL,
    previous_snapshot_json TEXT NOT NULL,
    new_snapshot_json TEXT NOT NULL,
    reverted_lineage_id TEXT,
    actor TEXT NOT NULL,
    reason TEXT NOT NULL,
    confidence DOUBLE PRECISION,
    created_at TEXT NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX track_lineage_primary_time ON track_lineage_events (primary_track_id, created_at);
CREATE INDEX track_lineage_reverted ON track_lineage_events (reverted_lineage_id);

CREATE TABLE track_associations (
    association_id TEXT NOT NULL PRIMARY KEY,
    track_id TEXT NOT NULL REFERENCES tracks (track_id),
    vessel_mmsi TEXT,
    emitter_id TEXT REFERENCES emitters (emitter_id),
    status TEXT NOT NULL CHECK (status IN ('suggested', 'confirmed', 'rejected')),
    confidence DOUBLE PRECISION NOT NULL,
    reason TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    proposed_by TEXT NOT NULL,
    proposed_at TEXT NOT NULL,
    decided_by TEXT,
    decided_at TEXT,
    decision_reason TEXT,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX track_associations_track_status ON track_associations (track_id, status);

CREATE TABLE assets (
    asset_id TEXT NOT NULL PRIMARY KEY,
    name TEXT NOT NULL,
    asset_type TEXT NOT NULL CHECK (
        asset_type IN ('sensor_station', 'uav', 'patrol_vessel', 'shore_station')
    ),
    availability TEXT NOT NULL CHECK (
        availability IN ('available', 'busy', 'maintenance', 'offline')
    ),
    lat DOUBLE PRECISION,
    lon DOUBLE PRECISION,
    synthetic_cost DOUBLE PRECISION NOT NULL,
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic IN (0, 1)),
    updated_at TEXT NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE tasks (
    task_id TEXT NOT NULL PRIMARY KEY,
    event_id TEXT REFERENCES events (event_id),
    asset_id TEXT REFERENCES assets (asset_id),
    assignee TEXT,
    status TEXT NOT NULL CHECK (
        status IN ('draft', 'approved', 'in_progress', 'completed', 'cancelled')
    ),
    approval_record_json TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1
);
