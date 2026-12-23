# 0008 — Env-only server configuration; admin panel removed

## Status

Accepted, 2026-12-23. Supersedes ADR 0004. Re-scopes roadmap 4.5; retires the
admin auth surface built in Phase 1 from the product.

## Context

ADR 0004 assumed a single-admin web panel as the only place to enter and
rotate runtime secrets: encrypted `secrets` table, master key from env,
write-only admin UI, admin auth (Phase 1 task 1.7). The 2026-12-23 pivot
removed the admin panel entirely: the product is Discord-only for subscribers
and owner, and all operator configuration (tokens, LLM provider/models, MCPs,
secrets) lives in a server-side env/config file. There is no admin web UI and
no admin login.

Two needs remain: (1) global operator secrets — env/config file on the server;
(2) per-subscriber myfund credentials — must be stored encrypted, write-only,
and never returned. The existing Fernet secrets service can serve (2) scoped
per subscriber.

## Decision

- **No admin surface:** no admin web pages, no admin login/session/API
  endpoints. The Phase 1 admin auth surface and admin UI plans are removed from
  the product (cleanup tracked under Phase 6). `/health` remains.
- **Operator configuration:** all global tokens, LLM provider/base URL/models,
  MCP credentials, Discord bot token, owner myfund key, and other secrets live
  in the server-side env/config file (`SECRET_MASTER_KEY` remains env-only).
  Files are gitignored and deploy-untouched; changes mean edit + DirectAdmin
  restart.
- **Precedence:** env/config file over defaults. Per-subscriber myfund
  credentials are not global config: they are stored encrypted in the
  existing secrets store, keyed/scoped per subscriber, encrypted with the
  master key from env only. Write-only: masked hint may be shown, values are
  never echoed, returned, logged, or placed in channel messages; `/myfund
  unlink` deletes them.
- **Inspection:** no admin spend/config dashboard in MVP; owner-visible status
  comes through Discord commands (`/status`, `/config show`) backed by
  per-subscriber LLM/job logs written from day 1.
- **Rotation:** rotate exposed secrets via env edit + restart; task 4.5 (#21)
  becomes rotation and env hygiene for secrets exposed in chat on 2026-11-30.

## Consequences

- Small attack surface: no admin session cookies, no login rate-limit surface,
  no response path that could ever return a secret.
- Operator knobs (models, providers) change only by editing the server env
  file and restarting — no live UI; accepted trade-off.
- Per-subscriber linking still needs encryption at rest, so the secrets
  service and `SECRET_MASTER_KEY` stay in the architecture; only the admin
  entry UI disappears.
- Existing Phase 1 admin auth / secrets-admin code becomes dead code to remove
  (or park until removal) in a Phase 6 cleanup task.

## Rejected alternatives

- **Keep the admin panel** — explicitly rejected by the product pivot; owner
  configures from the server file, subscribers from Discord.
- **Plaintext env for per-subscriber myfund keys** — per-user credentials are
  data, not deployment config; encrypted per-subscriber storage is required.
- **Accept myfund keys in Discord channels** — channel history is readable by
  server members/admins; secrets are refused in ordinary input, only the
  dedicated modal path is allowed.
- **Try to reuse the admin UI for subscribers** — subscribers are not admins;
  no web login exists in the product.
