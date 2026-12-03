-- 2026-12-02: desktop -> cloud watchlist sync, and the weekly reminder.
-- Additive only: the previous Worker version ignores these columns, so this
-- can run before the new code deploys. Applied to production D1 on
-- 2026-12-02; schema.sql carries the same columns for a fresh database.

-- SHA-256 of the per-install sync credential the desktop app sends to POST /sync.
ALTER TABLE users ADD COLUMN sync_token_hash TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_sync_token ON users (sync_token_hash);

-- Thresholds the state was computed against (an edit re-baselines silently),
-- and the ISO week of the last reminder or crossing notice.
ALTER TABLE alert_state ADD COLUMN low_threshold REAL;
ALTER TABLE alert_state ADD COLUMN high_threshold REAL;
ALTER TABLE alert_state ADD COLUMN reminder_week TEXT;
