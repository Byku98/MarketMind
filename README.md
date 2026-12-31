<p align="center">
  <img src="docs/assets/marketmind-logo.jpg" alt="MarketMind logo" width="220">
</p>

# MarketMind

An AI-powered financial market intelligence tool — briefings on stocks,
ETFs and bonds instead of 8 hours of web reading.

**See the signals. Understand the market.**

- Collectors: GPW XLS archives, news RSS, myfund portfolios, NBP FX
- Token-tiered AI pipeline (cheap triage → strong synthesis, pre-filtered)
- Multi-tenant Discord app: invite-only subscribers with private fixed
  channels, configured through slash commands and an approval-gated
  config agent; no admin panel (operator config in the server env file)
- Sanitized public showcase page — no login, no strategy details
- SQLite (WAL), FastAPI, in-process scheduler, SEOHost/Passenger deploy

## Status

- Design: closed (`docs/planning/design-tree.md`) — multi-tenant Discord
  pivot 2026-12-23 (`docs/adr/0007`, `0008`); plan in `docs/tech/roadmap.md`
- **Phase 1 complete** — FastAPI skeleton, encrypted secrets, DB +
  migrations, `/health` (admin auth removed in Phase 6)
- **Live:** `v0.2.0` at https://marketmind.tomaszbyczek.pl/backend/health
  (SEOHost/Passenger, tag-driven FTP deploy; Phase 2 collectors on board)
- Next: Phase 3 AI intelligence + Phase 6 Discord multi-tenant interface

## Development

```sh
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"     # Windows; on *nix: .venv/bin/pip
.venv/Scripts/ruff check app tests        # gate 1
.venv/Scripts/pytest                      # gate 2
```

Configuration lives in a gitignored `.env` on the server (`SECRET_MASTER_KEY`,
LLM/source keys, Discord bot token; see `docs/tech/architecture.md`).

## Deploy

Tag-driven FTP deploy to SEOHost Passenger (`v*` tag on `main`): see
[`docs/tech/deploy.md`](docs/tech/deploy.md) for server setup, repo secrets,
release flow and rollback.
