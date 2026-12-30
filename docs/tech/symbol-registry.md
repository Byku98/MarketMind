# MarketMind — Symbol Registry Design (Phase 2.0, #10)

Status: **agreed 2026-12-30** (Phase 2.0, #10). Implementation follows in
migration `0002` + registry/mapping loader.

## 1. Goals

- One canonical symbol identity for every instrument MarketMind tracks:
  GPW stocks (WIG20/WIG80), GPW ETFs, GPW indices, US large caps, later bonds.
- A **dynamic tracked set**: index/ETF composition changes are history rows,
  never destructive updates; old prices/feeds stay interpretable.
- One **per-source mapping** table — GPW tickers are not Yahoo symbols, and
  myfund/RSS may use different spellings. No heuristics at collect time.
- Owner-curated catalog (ADR 0008: no admin UI). Runtime subscriber choices
  (Phase 6.2/6.5 `/track`) choose from this catalog, never invent symbols.

Non-goals for 2.0: fetching data (2.1–2.4), subscriber subscriptions
(`tracked_symbols`, owned by Phase 6.1/#58), portfolio/holdings matching
(2.3/3.x), crypto (fixed `#crypto` placeholder, sourcing #70).

## 2. Canonical identity

`symbols` (already in `0001_init.sql`) is the canonical registry. Migration
`0002` adds:

| Column | Type | Meaning |
|---|---|---|
| `asset_class` | TEXT NOT NULL DEFAULT `'stock'` | `stock` \| `etf` \| `index` \| `bond` \| `other` |
| `currency` | TEXT | trading currency (`PLN`, `USD`, …) |
| `isin` | TEXT | optional, unique when present |
| `updated_at` | TEXT NOT NULL | last registry edit (ISO-8601 UTC); migration backfills pre-existing rows, loader writes it on upsert |

Identity key stays `UNIQUE (ticker, exchange)`:

- `ticker` — uppercase, trimmed canonical ticker (e.g. `PKO`, `AAPL`,
  `ETFW20L`, `WIG20`).
- `exchange` — canonical namespace, NOT the source's symbol suffix:
  - `GPW` — GPW equities, ETFs and indices (e.g. `PKO`/`GPW`,
    `WIG20`/`GPW`).
  - `US` — US-listed large caps (e.g. `AAPL`/`US`).
  - Later venues add their own code; source-specific suffixes live only in
    `symbol_mappings`.
- `asset_class` drives future routing (`#stocks`, `#etfs`, `#bonds`).
- `active = 1` means the symbol is in the owner-curated catalog. Deactivating
  hides it from `/track` and stops schedule-driven fetches; it never deletes
  price history. Rows are never hard-deleted.

Indices are symbols too (`WIG20`/`GPW`, `asset_class='index'`), so they can
be members of `symbol_constituents` as containers and later priced/tracked.

## 3. Per-source mapping

```sql
CREATE TABLE symbol_mappings (
    id               INTEGER PRIMARY KEY,
    symbol_id        INTEGER NOT NULL REFERENCES symbols(id),
    source           TEXT NOT NULL,        -- gpw_xls | yahoo_rss | myfund | ...
    source_symbol    TEXT NOT NULL,        -- exact string the source expects
    source_exchange  TEXT NOT NULL DEFAULT '',  -- optional source namespace
    active           INTEGER NOT NULL DEFAULT 1,
    notes            TEXT,
    updated_at       TEXT NOT NULL,
    UNIQUE (source, source_exchange, source_symbol)
);
CREATE INDEX idx_symbol_mappings_symbol ON symbol_mappings (symbol_id, source);
```

`source_exchange` is `NOT NULL DEFAULT ''` so `UNIQUE` behaves identically
on SQLite and Postgres (NULLs compare distinct).

Seed mappings (known from research; each verified in its collector issue):

| `source` | `source_symbol` example | Notes |
|---|---|---|
| `gpw_xls` | `PKO` | Exact ticker as in GPW archive XLS; verify in #11 |
| `yahoo_rss` | `PKO.WA` (GPW), `AAPL` (US) | Drives per-ticker Yahoo RSS feed URL; stored explicitly, never derived at runtime — `.WA` is the common pattern, exceptions stay possible |
| `myfund` | as returned by myfund | Verify in #13 |

`nbp` does not need symbol mappings: FX uses `fx_rates(date, base, quote)`
directly. RSS portal feeds are source-level (`sources`), not per-symbol;
only Yahoo per-ticker feeds use `source='yahoo_rss'`.

Rules:

1. **Exact lookup only.** Collectors call
   `resolve_symbol(source, source_symbol, source_exchange='')`; adapters trim
   and normalize before lookup, but never guess (`PKO` != `PKO.WA`).
2. **Unmapped rows are skipped and counted, not auto-created.** A collector
   that sees an unmapped source symbol logs `unmapped` count + sample in
   `job_runs.counts_json` and skips the row; no automatic symbol/mapping
   creation (prevents typo tickers from polluting prices).
3. **One symbol may map to many sources; one source symbol maps to at most
   one canonical symbol** (the UNIQUE above). Re-pointing a mapping is an
   update + `notes`, not a delete.
4. Mapping for a symbol/source absent → that symbol is simply not collected
   from that source (e.g. a GPW ETF without a verified Yahoo symbol skips
   Yahoo headline feeds but still gets GPW prices).
5. Seeds/mappings are versioned in repo seed data (`app/symbols/seed.py` or
   equivalent); runtime owner edits go through the config agent slash
   commands (Phase 6.4) and are audited. No UI form in 2.0.

Yahoo URL generation: `https://feeds.finance.yahoo.com/rss/2.0/headline?s=<source_symbol>`
(template in config; mapping row supplies `source_symbol`), so tracked
symbols drive feeds automatically.

## 4. Dynamic composition history

Indices (WIG20/WIG80) and ETFs are containers whose members change over time.
One table covers both:

```sql
CREATE TABLE symbol_constituents (
    id            INTEGER PRIMARY KEY,
    container_id  INTEGER NOT NULL REFERENCES symbols(id),  -- index or ETF
    member_id     INTEGER NOT NULL REFERENCES symbols(id),
    valid_from    TEXT NOT NULL,   -- YYYY-MM-DD, effective date
    valid_to      TEXT,            -- NULL = still current
    weight        TEXT,            -- exact decimal TEXT (ADR 0001), nullable
    source        TEXT NOT NULL,   -- gpw_index | gpw_kalendarium | manual
    notes         TEXT,
    UNIQUE (container_id, member_id, valid_from),
    CHECK (valid_to IS NULL OR valid_to >= valid_from),
    CHECK (container_id <> member_id)
);
CREATE INDEX idx_symbol_constituents_active
    ON symbol_constituents (container_id, valid_to);
```

- **Current membership** = `valid_to IS NULL AND valid_from <= today`.
- **Composition change** = close the old row (`valid_to = new_from - 1 day`)
  and insert the new row; history is never overwritten or deleted. A symbol
  leaving and later returning gets a new row.
- Inputs: GPW index composition and kalendarium events
  (`gpw.pl/rss-kalendarium-zdarzen` covers per-ETF composition changes) are
  parsed on schedule; applying a change reconciles against current rows.
  `source='manual'` covers owner corrections.
- US large caps: no automated membership feed in MVP; they are owner-curated
  `symbols` rows (catalog = `active`) with a `yahoo_rss` mapping. No
  artificial US container needed.
- Subscriber tracking is deliberately **not** here: Phase 6.1/#58 adds
  `tracked_symbols(subscriber_id, symbol_id, PK pair)` referencing
  `symbols(id)`, with asset class taken from `symbols.asset_class`.
  Per-subscriber views are filtered over the shared registry.

## 5. Resolving a daily flow

1. Collector reads a source row with `(source_symbol)` → exact lookup in
   `symbol_mappings` → canonical `symbol_id` → `(ticker, exchange)` used in
   `prices`/`articles` matches.
2. Yahoo RSS sync iterates active `symbols` joined to active `yahoo_rss`
   mappings → one feed URL per tracked symbol; composition changes therefore
   change the fetch set automatically.
3. Daily composition reconciliation reads index/ETF sources → writes
   `symbol_constituents` rows; code querying `current constituents(container)`
   gets the as-of-today set and, for backtests/analysis, as-of-any-date set.

## 6. Migration `0002` (implemented in #79)

- `ALTER TABLE symbols ADD COLUMN` × 4 (`asset_class`, `currency`, `isin`,
  `updated_at`); backfill existing rows (`asset_class='stock'`, `updated_at`
  = migration timestamp).
- `CREATE TABLE symbol_mappings` + index.
- `CREATE TABLE symbol_constituents` + index.
- Seed current index containers + mappings in repo seed data (idempotent
  upsert by `(ticker, exchange)` / `(source, source_exchange,
  source_symbol)`); equity/ETF symbols and venue mappings are populated and
  verified when #11 parses the GPW archive.

Migration must stay Postgres-migratable: ISO-8601 UTC TEXT timestamps,
INTEGER PKs, no SQLite-only types, no strict-FK breakage.

## 7. Settled decisions (2026-12-30)

1. Canonical exchange codes are the short namespaces `GPW` / `US` — **not**
   MIC codes (`XWAR`/`XNYS`/`XNAS`); any venue precision lives in
   `symbol_mappings.source_exchange` if ever needed.
2. Symbol additions (`asset_class`, `currency`, `isin`, `updated_at`) and the
   two new tables `symbol_mappings` + `symbol_constituents` as above.
3. `tracked_symbols` stays in Phase 6.1/#58, referencing `symbols(id)`.
4. Seed catalog source: repo seed ships the index containers (WIG20/WIG80)
   now; stock/ETF/US-large-cap symbols and their verified per-source mappings
   are added from #11's GPW archive parser output — never invented ahead of
   verification. The seed loader is idempotent and preserves existing
   `asset_class` and owner-deactivated `active` state; owner edits via config
   agent later.
