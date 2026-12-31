-- Phase 6.1 multi-tenant subscriber schema + Phase 6.3 channel routing.
-- Conventions: ISO-8601 UTC TEXT timestamps, INTEGER PKs, TEXT money/quantities.

CREATE TABLE subscribers (
    id              INTEGER PRIMARY KEY,
    discord_user_id TEXT NOT NULL UNIQUE,
    display_name    TEXT,
    role            TEXT NOT NULL DEFAULT 'subscriber'
                    CHECK (role IN ('owner', 'subscriber')),
    language        TEXT NOT NULL DEFAULT 'pl' CHECK (language IN ('pl', 'en')),
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE UNIQUE INDEX idx_subscribers_single_owner
    ON subscribers (role) WHERE role = 'owner';

CREATE TABLE subscriber_profiles (
    subscriber_id    INTEGER PRIMARY KEY REFERENCES subscribers(id),
    preferences_json TEXT NOT NULL DEFAULT '{}',
    updated_at       TEXT NOT NULL
);

CREATE TABLE subscriber_tracked_symbols (
    subscriber_id INTEGER NOT NULL REFERENCES subscribers(id),
    symbol_id     INTEGER NOT NULL REFERENCES symbols(id),
    created_at    TEXT NOT NULL,
    PRIMARY KEY (subscriber_id, symbol_id)
);

CREATE TABLE subscriber_purchases (
    id            INTEGER PRIMARY KEY,
    subscriber_id INTEGER NOT NULL REFERENCES subscribers(id),
    symbol        TEXT NOT NULL,
    asset_type    TEXT NOT NULL DEFAULT 'stock',
    qty           TEXT NOT NULL,
    price         TEXT NOT NULL,
    currency      TEXT NOT NULL DEFAULT 'PLN',
    purchased_at  TEXT NOT NULL,
    wrapper       TEXT NOT NULL DEFAULT 'regular'
                  CHECK (wrapper IN ('IKE', 'IKZE', 'OKI', 'regular')),
    source        TEXT NOT NULL DEFAULT 'manual',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE INDEX idx_subscriber_purchases_subscriber
    ON subscriber_purchases (subscriber_id, symbol);

CREATE TABLE subscriber_sources (
    subscriber_id INTEGER NOT NULL REFERENCES subscribers(id),
    source_id     INTEGER NOT NULL REFERENCES sources(id),
    created_at    TEXT NOT NULL,
    PRIMARY KEY (subscriber_id, source_id)
);

CREATE TABLE subscriber_channel_routes (
    subscriber_id      INTEGER NOT NULL REFERENCES subscribers(id),
    channel_key        TEXT NOT NULL,
    discord_channel_id TEXT NOT NULL UNIQUE,
    category_id        TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    PRIMARY KEY (subscriber_id, channel_key)
);

CREATE TABLE audit_log (
    id            INTEGER PRIMARY KEY,
    subscriber_id INTEGER REFERENCES subscribers(id),
    action        TEXT NOT NULL,
    payload_json  TEXT,
    created_at    TEXT NOT NULL
);

CREATE INDEX idx_audit_log_subscriber_time
    ON audit_log (subscriber_id, created_at);

ALTER TABLE llm_calls ADD COLUMN subscriber_id INTEGER;
ALTER TABLE job_runs ADD COLUMN subscriber_id INTEGER;
