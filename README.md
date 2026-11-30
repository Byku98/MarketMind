<p align="center">
  <img src="docs/assets/marketmind-logo.jpg" alt="MarketMind logo" width="220">
</p>

# MarketMind

An AI-powered financial market intelligence tool — briefings on stocks,
ETFs and bonds instead of 8 hours of web reading.

**See the signals. Understand the market.**

- Collectors: GPW XLS archives, news RSS, myfund portfolios, NBP FX
- Token-tiered AI pipeline (cheap triage → strong synthesis, pre-filtered)
- Daily briefing delivered to Discord; sanitized public landing page
- Personal tool — SQLite (WAL), FastAPI, in-process scheduler

## Status

- Design: closed (`docs/planning/design-tree.md`) — plan in
  `docs/tech/roadmap.md`, decisions in `docs/adr/`
- **Phase 1 complete** — FastAPI skeleton, encrypted secrets, DB +
  migrations, admin auth, `/health`
- Next: Phase 2 collectors

## Development

```sh
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"     # Windows; on *nix: .venv/bin/pip
.venv/Scripts/ruff check app tests        # gate 1
.venv/Scripts/pytest                      # gate 2
```

Configuration lives in a gitignored `.env` (`SECRET_MASTER_KEY`,
`APP_ADMIN_PASSWORD`, source keys). See `docs/tech/architecture.md`.
