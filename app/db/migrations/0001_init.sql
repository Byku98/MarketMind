-- MarketMind initial schema (ADR 0001: SQLite, Postgres-migratable types).
-- Conventions: ISO-8601 UTC TEXT timestamps, INTEGER PKs (no AUTOINCREMENT),
-- money/quantities as TEXT (exact decimal handling; NUMERIC on Postgres).

CREATE TABLE sources (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,             -- gpw_xls | rss | myfund | nbp | ...
    name        TEXT NOT NULL,
    url         TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    config_json TEXT,
    UNIQUE (kind, name)
);

CREATE TABLE articles (
    url_hash     TEXT PRIMARY KEY,         -- sha256 of normalized URL
    source_id    INTEGER NOT NULL REFERENCES sources(id),
    title        TEXT NOT NULL,
    url          TEXT NOT NULL,
    published_at TEXT,
    collected_at TEXT NOT NULL,
    content_hash TEXT,
    triage_json  TEXT,                     -- cheap-model stage output
    analysis_json TEXT                    -- strong-model stage output
);

CREATE TABLE symbols (
    id       INTEGER PRIMARY KEY,
    ticker   TEXT NOT NULL,
    exchange TEXT,
    name     TEXT,
    active   INTEGER NOT NULL DEFAULT 1,
    UNIQUE (ticker, exchange)
);

CREATE TABLE portfolios (
    id             INTEGER PRIMARY KEY,
    source         TEXT NOT NULL,          -- myfund | community | manual
    external_id    TEXT,
    name           TEXT NOT NULL,
    tier           TEXT CHECK (tier IN ('long', 'savings')),
    base_currency  TEXT NOT NULL DEFAULT 'PLN',
    last_synced_at TEXT,
    UNIQUE (source, external_id)
);

CREATE TABLE holdings (
    id           INTEGER PRIMARY KEY,
    portfolio_id INTEGER NOT NULL REFERENCES portfolios(id),
    ticker       TEXT NOT NULL,
    units        TEXT,
    avg_cost     TEXT,
    currency     TEXT,
    as_of        TEXT NOT NULL,            -- snapshot date
    raw_json     TEXT
);

CREATE TABLE prices (
    id       INTEGER PRIMARY KEY,
    ticker   TEXT NOT NULL,
    exchange TEXT,
    date     TEXT NOT NULL,
    close    TEXT,                         -- TEXT: exact decimals (ADR 0001)
    currency TEXT,
    source   TEXT NOT NULL,
    UNIQUE (ticker, exchange, date, source)
);

CREATE TABLE fx_rates (
    id     INTEGER PRIMARY KEY,
    date   TEXT NOT NULL,
    base   TEXT NOT NULL,
    quote  TEXT NOT NULL,
    rate   TEXT NOT NULL,
    source TEXT NOT NULL,
    UNIQUE (date, base, quote)
);

CREATE TABLE briefings (
    id             INTEGER PRIMARY KEY,
    date           TEXT NOT NULL,
    channel        TEXT NOT NULL,          -- discord webhook target
    payload_json   TEXT NOT NULL,
    status         TEXT NOT NULL,          -- sent | empty | failed
    reason_if_empty TEXT,
    UNIQUE (date, channel)
);

CREATE TABLE llm_calls (
    id         INTEGER PRIMARY KEY,
    task       TEXT NOT NULL,              -- triage | synthesis | analysis
    model      TEXT NOT NULL,
    tokens_in  INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    cost_est   TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE job_runs (
    id          INTEGER PRIMARY KEY,
    job         TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL,             -- ok | failed | partial
    counts_json TEXT,
    error       TEXT
);

CREATE TABLE secrets (
    name       TEXT PRIMARY KEY,           -- env-style: MYFUND_API_KEY, ...
    ciphertext TEXT NOT NULL,              -- Fernet token (ADR 0004)
    hint       TEXT NOT NULL,              -- masked, e.g. '••••ab12'
    updated_at TEXT NOT NULL
);

CREATE TABLE settings (
    key        TEXT PRIMARY KEY,           -- admin-managed knobs
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX idx_articles_source_time ON articles (source_id, published_at);
CREATE INDEX idx_prices_ticker_date ON prices (ticker, date);
CREATE INDEX idx_job_runs_job ON job_runs (job, started_at);
