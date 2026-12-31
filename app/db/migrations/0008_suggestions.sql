-- Persisted deterministic screening notes for the suggestion engine
-- (Phase 3.6, #33). Anti-spam state: active/resolved, first/last emitted.

CREATE TABLE suggestions (
    id               TEXT NOT NULL,
    subscriber_id    INTEGER NOT NULL DEFAULT 0,
    rule_id          TEXT NOT NULL,
    subject_key      TEXT NOT NULL,
    kind             TEXT NOT NULL,
    payload_json     TEXT NOT NULL,
    first_seen_at    TEXT NOT NULL,
    last_emitted_at  TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('active', 'resolved')),
    PRIMARY KEY (subscriber_id, id)
);

CREATE INDEX idx_suggestions_subject_status
    ON suggestions (subscriber_id, rule_id, subject_key, status);
