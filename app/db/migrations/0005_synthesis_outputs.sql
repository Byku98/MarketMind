-- Synthesis outputs cache (Phase 3.3, #30): strong-model market summary and
-- watchlist company analyses keyed by input content hash + prompt version,
-- with TTL (expires_at).

CREATE TABLE synthesis_outputs (
    id             INTEGER PRIMARY KEY,
    kind           TEXT NOT NULL CHECK (kind IN ('market', 'company')),
    subject        TEXT NOT NULL,             -- 'market' or symbol ticker
    prompt_version TEXT NOT NULL,
    input_hash     TEXT NOT NULL,
    model          TEXT NOT NULL,
    output_json    TEXT NOT NULL,             -- {text, key_points, risks}
    created_at     TEXT NOT NULL,
    expires_at     TEXT NOT NULL,
    UNIQUE (kind, subject, prompt_version, input_hash)
);

CREATE INDEX idx_synthesis_outputs_expires
    ON synthesis_outputs (kind, subject, expires_at);
