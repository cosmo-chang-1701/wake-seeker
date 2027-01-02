-- 執行期 AIS 資料來源模式設定與不可變切換稽核紀錄（雙重方言相容：SQLite 與 PostgreSQL 共用）。

CREATE TABLE ais_runtime_settings (
    settings_id TEXT NOT NULL PRIMARY KEY CHECK (settings_id = 'default'),
    mode TEXT NOT NULL CHECK (mode IN ('synthetic', 'live')),
    updated_by TEXT NOT NULL,
    updated_role TEXT NOT NULL,
    reason TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE ais_mode_audit_log (
    audit_id TEXT NOT NULL PRIMARY KEY,
    action TEXT NOT NULL CHECK (action IN ('mode_changed', 'permission_denied')),
    actor TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    previous_mode TEXT CHECK (previous_mode IS NULL OR previous_mode IN ('synthetic', 'live')),
    new_mode TEXT NOT NULL CHECK (new_mode IN ('synthetic', 'live')),
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX ais_mode_audit_log_created_at ON ais_mode_audit_log (created_at);
