# 0001 — SQLite (WAL) with Postgres-migratable schema

## Status

Accepted, 2026-11-30

## Context

MarketMind needs a durable store for prices, articles, portfolio snapshots,
briefings, job runs, and secrets. The vision doc assumed Postgres/Supabase, but
production runs on SEOHost shared hosting (LiteSpeed + Passenger) where we get
exactly one application process and no second database service. Deployment is
FTP(S) upload-only: `data/` is never touched by deploys, so the database must
live as files under `data/` on the server.

## Decision

SQLite in WAL mode as the sole database.

- WAL pragma is set on **every** connection (no reliance on DB-file defaults).
- Single DB file under `data/` (deploy-untouched path).
- The schema is written so a future Postgres move is mechanical, not a
  rewrite:
  - timestamps as ISO-8601 TEXT, never SQLite epoch/Julian forms;
  - no SQLite-only types, collations, or constraint syntax;
  - no `AUTOINCREMENT` — explicit `INTEGER PRIMARY KEY` (rowid alias),
    which Postgres maps to `BIGSERIAL`/identity without surprises;
  - FKs enforced with `PRAGMA foreign_keys = ON` per connection.

Concretely, this constrains migrations and type choices from task 1.6
(`docs/tech/roadmap.md`) onward. The Postgres move itself is not planned —
the schema discipline just keeps the door open.

## Consequences

- Zero operational footprint on shared hosting: backup = copy the file
  (plus WAL checkpoint), restore = copy back.
- Single-writer reality: collectors, scheduler, and web share one process
  (per ADR 0006 and design-tree Q10), so write contention stays negligible.
- WAL produces `-wal`/`-shm` sidecar files under `data/`; deploy tooling
  must not delete them (upload-only rule already covers this).
- Column types are less expressive than native Postgres (e.g. no `NUMERIC`
  enforcement) — precision rules live in the application layer.
- Any schema feature beyond this dialect needs an ADR first.

## Rejected alternatives

- **Postgres/Supabase now** — shared hosting offers no second service; would
  break the single-app deployment model (design-tree Q10) and add credentials,
  network, and failover concerns a personal tool does not need.
- **JSON-file storage** — no transactions, no crash safety, and every query
  becomes application-side scanning; secrets and price history demand
  transactional integrity.
- **SQLite in default journal mode** — loses concurrent reader/writer
  behavior; WAL is the cheap pragma that makes the single-file choice safe
  under the in-process scheduler.
