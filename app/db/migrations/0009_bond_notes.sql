-- Monthly treasury-bond screening note snapshots (Phase 3.7, #34):
-- deterministic inputs/rendered payload + content hash for audit/idempotence.

CREATE TABLE bond_notes (
    id            INTEGER PRIMARY KEY,
    as_of         TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    UNIQUE (as_of, content_hash)
);
