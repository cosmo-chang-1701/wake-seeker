-- 站台事件：以站台心跳為關聯依據且沒有座標，故放寬關聯種類與座標限制並記錄站台。
-- 沿用原限制名稱，讓後續 migration 可用同一名稱調整。
ALTER TABLE correlations DROP CONSTRAINT correlations_kind_check;
ALTER TABLE correlations ADD CONSTRAINT correlations_kind_check
    CHECK (kind IN ('rf_ais', 'ais_track', 'station_heartbeat'));

ALTER TABLE events ALTER COLUMN lat DROP NOT NULL;
ALTER TABLE events ALTER COLUMN lon DROP NOT NULL;
ALTER TABLE events ADD COLUMN station_id TEXT;
