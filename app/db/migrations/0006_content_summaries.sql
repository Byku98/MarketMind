-- Content summary cache (Phase 3.4, #31): URL-hash keyed summaries with a
-- content hash so unchanged article content is never re-summarized.

CREATE TABLE content_summaries (
    url_hash       TEXT PRIMARY KEY REFERENCES articles(url_hash),
    content_hash   TEXT NOT NULL,
    summary        TEXT NOT NULL,
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
