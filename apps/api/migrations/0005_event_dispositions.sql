-- 人工處置稽核表。兩種方言共用。
-- seq 為每個事件內的處置順序：時間戳只到毫秒且可能因時鐘調整倒退，不能用來排序歷程。

CREATE TABLE event_dispositions (
    disposition_id TEXT NOT NULL PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events (event_id),
    seq INTEGER NOT NULL,
    previous_status TEXT NOT NULL CHECK (
        previous_status IN ('pending', 'confirmed', 'false_positive', 'monitoring')
    ),
    new_status TEXT NOT NULL CHECK (
        new_status IN ('confirmed', 'false_positive', 'monitoring')
    ),
    operator_role TEXT NOT NULL CHECK (
        operator_role IN ('duty_operator', 'data_engineer', 'system_admin')
    ),
    note TEXT NOT NULL,
    disposed_at TEXT NOT NULL,
    UNIQUE (event_id, seq)
);
CREATE INDEX event_dispositions_time ON event_dispositions (event_id, disposed_at);
