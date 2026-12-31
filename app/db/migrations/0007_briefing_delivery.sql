-- Delivery tracking for briefings (Phase 3.9, #36): attempts, sent time and
-- last delivery error; statuses composed|empty (composer) and sent|failed
-- (delivery).

ALTER TABLE briefings ADD COLUMN delivery_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE briefings ADD COLUMN delivered_at TEXT;
ALTER TABLE briefings ADD COLUMN delivery_error TEXT;
