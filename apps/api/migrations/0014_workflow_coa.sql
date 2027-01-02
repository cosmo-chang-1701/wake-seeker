-- M7 民用決策工作流、行動方案（COA）與不可變工作流稽核紀錄（雙重方言相容：SQLite 與 PostgreSQL 共用）。

CREATE TABLE workflow_cases (
    case_id TEXT NOT NULL PRIMARY KEY,
    event_id TEXT REFERENCES events (event_id),
    track_id TEXT,
    title TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high')),
    status TEXT NOT NULL CHECK (
        status IN ('new', 'triaged', 'assigned', 'monitoring', 'resolved', 'dismissed')
    ),
    assignee TEXT,
    dismissal_reason_code TEXT CHECK (
        dismissal_reason_code IS NULL
        OR dismissal_reason_code IN (
            'false_alarm',
            'known_traffic',
            'sensor_artifact',
            'duplicate_event',
            'other'
        )
    ),
    lat DOUBLE PRECISION,
    lon DOUBLE PRECISION,
    source TEXT NOT NULL,
    station TEXT,
    position_at TEXT,
    age_s DOUBLE PRECISION,
    sla_due_at TEXT NOT NULL,
    sla_due_at_ms BIGINT NOT NULL,
    escalated INTEGER NOT NULL DEFAULT 0 CHECK (escalated IN (0, 1)),
    escalated_at TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX workflow_cases_status_severity ON workflow_cases (status, severity);
CREATE INDEX workflow_cases_sla ON workflow_cases (escalated, sla_due_at_ms);

CREATE TABLE action_plans (
    plan_id TEXT NOT NULL PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES workflow_cases (case_id),
    action_type TEXT NOT NULL CHECK (
        action_type IN (
            'increase_sampling',
            'dispatch_uav',
            'notify_patrol_vessel',
            'contact_port',
            'continue_monitoring'
        )
    ),
    label TEXT NOT NULL,
    time_to_effect_min DOUBLE PRECISION NOT NULL,
    coverage_gain DOUBLE PRECISION NOT NULL,
    synthetic_cost DOUBLE PRECISION NOT NULL,
    risk_score DOUBLE PRECISION NOT NULL,
    total_score DOUBLE PRECISION NOT NULL,
    approval_level TEXT NOT NULL CHECK (approval_level IN ('low', 'medium', 'high')),
    status TEXT NOT NULL CHECK (status IN ('proposed', 'approved', 'rejected')),
    weights_json TEXT NOT NULL,
    factors_json TEXT NOT NULL,
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic IN (0, 1)),
    proposed_by TEXT NOT NULL,
    proposed_at TEXT NOT NULL,
    decided_by TEXT,
    decided_role TEXT,
    decided_at TEXT,
    decision_reason TEXT,
    task_id TEXT REFERENCES tasks (task_id)
);
CREATE INDEX action_plans_case_id ON action_plans (case_id, total_score);
CREATE INDEX action_plans_task_id ON action_plans (task_id);

CREATE TABLE workflow_audit_log (
    audit_id TEXT NOT NULL PRIMARY KEY,
    case_id TEXT,
    plan_id TEXT,
    task_id TEXT,
    action TEXT NOT NULL CHECK (
        action IN (
            'case_created',
            'status_transition',
            'sla_escalated',
            'plan_proposed',
            'plan_approved',
            'plan_rejected',
            'task_execution_updated',
            'permission_denied'
        )
    ),
    actor TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    previous_status TEXT,
    new_status TEXT,
    reason TEXT NOT NULL,
    details_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX workflow_audit_log_case_id ON workflow_audit_log (case_id, created_at);
CREATE INDEX workflow_audit_log_action_time ON workflow_audit_log (action, created_at);
