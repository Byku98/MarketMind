# 0005 — Migrations: lightweight versioned SQL runner

## Status

Accepted, 2026-11-30

## Context

Roadmap task 1.6 left the migrations approach open ("simple versioned SQL or
Alembic — pick in 1.2 follow-up"). The schema is small (~12 tables, settled in
the design tree), changes slowly, and is human-reviewed by a solo developer
plus agent. Alembic is the ecosystem default, but its autogenerate machinery
exists for exactly the situations MarketMind does not have: large teams,
frequent schema churn, and drift between hand-written and generated state.

## Decision

A small in-app runner over sequential numbered SQL files:

- Files: `migrations/0001_init.sql`, `0002_*.sql`, … — plain SQL, hand-written,
  committed to the repo.
- Tracking table: `schema_version` (version, applied_at, checksum).
- Ordering: apply all pending versions in numeric order; each migration runs
  inside a transaction (all-or-nothing per step).
- Integrity: at boot, the runner verifies recorded checksums; a mismatch
  refuses to start (fail fast — the deployed DB and the repo have diverged,
  and guessing is worse than stopping).
- Alembic is deliberately **not** adopted in the MVP. Revisit only if the
  Postgres migration (ADR 0001) actually happens.

Exit criterion linkage (roadmap Phase 1): migrations run clean twice —
fresh install and upgrade path.

## Consequences

- ~100 lines of runner code owned by the project instead of a dependency's
  API surface; behavior is fully legible in one file.
- Every schema change is a reviewed SQL diff — which matches the existing
  minimal, high-signal test convention: migration cleanliness is one of the
  gate tests.
- No autogenerate: schema drift is caught by the checksum gate plus tests,
  not by tooling diffing the live DB. Discipline replaces convenience.
- Down migrations are not supported (forward-only). Rollback = restore the
  DB file (ADR 0001 makes that cheap) or ship a corrective forward
  migration.

## Rejected alternatives

- **Alembic** — dependency + autogen complexity for a small, stable,
  human-reviewed schema; its version-table/config overhead buys power
  (autogenerate, offline SQL, branching merge revisions) this project does
  not use. Revisit if Postgres arrives.
- **No runner / manual ALTERs** — undocumented drift between server and
  repo; "what version is the prod DB?" becomes tribal knowledge; the
  fresh-install path stops being reproducible.
- **ORM-embedded migrations** (e.g. `create_all` + manual patches) — schema
  truth splits between Python models and the live DB; the checksum gate
  cannot see the difference.
