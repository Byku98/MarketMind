# 0004 — Secrets: encrypted-at-rest table, env master key, write-only admin

## Status

Accepted, 2026-11-30. Superseded 2026-12-23 by ADR 0008 (admin panel removed;
env-only operator config; encrypted secrets retained only for per-subscriber
myfund credentials).

## Context

Secrets (myfund REST key, Discord webhook URL, LLM API keys) must live on the
server outside git, be enterable at runtime through the admin panel, and never
leak through any API response. The admin panel has no "view secret" use case —
the operator enters or replaces a value once; after that they only need to
confirm *that* it exists and *when* it changed. Design tree (Secrets, decided
2026-11-29) and AGENTS.md conventions settle this; the ADR records the
mechanism.

## Decision

- **Storage:** a `secrets` table with columns `name`, ciphertext
  (AES-GCM/Fernet), `hint` (masked), `updated_at`.
- **Master key:** comes **only** from the `SECRET_MASTER_KEY` env var — never
  stored in the DB, never in git, never derivable from DB contents.
- **Admin panel is write-only:** enter / replace / delete. Display shows the
  masked hint (last 4 characters) plus `updated_at`. Secret values are never
  returned by any API response, admin or otherwise.
- **Read-time precedence:** env vars override DB secrets, giving deployment
  override without UI work (mirrors the config-layer precedence:
  env > secrets DB > default, roadmap 1.4).
- **Scope:** `get()` restricted to server internals; the service API is
  set/get/mask/delete (roadmap 1.5). Tests cover round-trip, masked display,
  and wrong-key failure.

## Consequences

- One plaintext risk surface: the master key in the server `.env`.
  Server-side `.env` is already git-never and deploy-untouched (roadmap 5.2
  rules), so the key's threat model reduces to server-file compromise.
- Boot-time self-test: `/health` includes a secrets round-trip check
  (roadmap 1.3), so a wrong/missing master key fails loudly, not mid-run.
- Rotation story: replace via admin UI re-encrypts under the same master
  key; master-key rotation requires re-entering all secrets (acceptable at
  this scale; cutover flow exists in roadmap 4.5).
- If `SECRET_MASTER_KEY` is lost, all DB-stored secrets are unrecoverable —
  by design; every secret is re-enterable via the UI or env var.

## Rejected alternatives

- **Env-vars-only** — no runtime rotation or entry via UI; every change is a
  server file edit + restart, and the admin panel loses its secrets
  management role (roadmap 4.5 cutover exists precisely to avoid living
  this way).
- **Master key stored in the DB** — defeats the encryption entirely: anyone
  with the DB file decrypts everything with it.
- **Plaintext column** — one DB dump (file copy, backup, accidental
  upload) leaks every key at once.
- **Reversible display for admins** — there is no operator need to see a
  stored value again; adding it doubles the leak surface for zero workflow
  benefit.
