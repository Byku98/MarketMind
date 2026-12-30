-- Symbol registry (Phase 2.0, #10/#79; docs/tech/symbol-registry.md).
-- Conventions: ISO-8601 UTC TEXT timestamps, INTEGER PKs, no SQLite-only types.

ALTER TABLE symbols
    ADD COLUMN asset_class TEXT NOT NULL DEFAULT 'stock'
    CHECK (asset_class IN ('stock', 'etf', 'index', 'bond', 'other'));
ALTER TABLE symbols ADD COLUMN currency TEXT;
ALTER TABLE symbols ADD COLUMN isin TEXT;
ALTER TABLE symbols ADD COLUMN updated_at TEXT NOT NULL DEFAULT '1970-01-01T00:00:00+00:00';

-- Backfill pre-existing symbols with the migration timestamp.
UPDATE symbols SET updated_at = '2026-12-30T00:00:00+00:00';

CREATE UNIQUE INDEX idx_symbols_isin
    ON symbols (isin) WHERE isin IS NOT NULL AND isin <> '';

CREATE TABLE symbol_mappings (
    id               INTEGER PRIMARY KEY,
    symbol_id        INTEGER NOT NULL REFERENCES symbols(id),
    source           TEXT NOT NULL,              -- gpw_xls | yahoo_rss | myfund | ...
    source_symbol    TEXT NOT NULL,              -- exact string the source expects
    source_exchange  TEXT NOT NULL DEFAULT '',   -- optional source namespace
    active           INTEGER NOT NULL DEFAULT 1,
    notes            TEXT,
    updated_at       TEXT NOT NULL,
    UNIQUE (source, source_exchange, source_symbol)
);

CREATE INDEX idx_symbol_mappings_symbol ON symbol_mappings (symbol_id, source);

-- At most one active mapping per symbol/source/namespace (deterministic
-- mapping_for; Postgres supports partial unique indexes too).
CREATE UNIQUE INDEX idx_symbol_mappings_active_symbol_source
    ON symbol_mappings (symbol_id, source, source_exchange) WHERE active = 1;

CREATE TABLE symbol_constituents (
    id            INTEGER PRIMARY KEY,
    container_id  INTEGER NOT NULL REFERENCES symbols(id),
    member_id     INTEGER NOT NULL REFERENCES symbols(id),
    valid_from    TEXT NOT NULL,                 -- YYYY-MM-DD, effective date
    valid_to      TEXT,                          -- NULL = still current
    weight        TEXT,                          -- exact decimal TEXT, nullable
    source        TEXT NOT NULL,                 -- gpw_index | gpw_kalendarium | manual
    notes         TEXT,
    UNIQUE (container_id, member_id, valid_from),
    CHECK (valid_to IS NULL OR valid_to >= valid_from),
    CHECK (container_id <> member_id)
);

CREATE INDEX idx_symbol_constituents_active
    ON symbol_constituents (container_id, valid_to);
