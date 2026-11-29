# MarketMind — Build Roadmap

The plan. Design tree holds the decisions; this file holds the sequence.
Each phase ends with explicit exit criteria — a phase is done when all of
them pass, not when the code exists. Update statuses as we go
(`[x]` done, `[~]` in progress, `[ ]` open).

Legend: 💰 = money logic — consult `investor` agent before building.
🔍 = source questions — dispatch `market-scout`.

## Phase 0 — Workspace & research foundation

Status: **done** (2026-11-29) except marked items.

- [x] Design tree closed (all decisions settled, `docs/planning/design-tree.md`)
- [x] Agents: `marketmind` (primary), `market-scout`, `investor`
- [x] Skill: `market-source-research` checklist
- [x] `AGENTS.md` conventions + hard invariants
- [x] 🔍 Source shortlist: 8 myfund portfolios + RSS portal set
      (`docs/planning/sources-shortlist.md`)
- [x] Session-log memory working (SESSION_LOG.md, TODO.md)
- [ ] P2 Glossary (`docs/glossary.md`) — domain-modeling pass
- [ ] P2 First ADRs (see Phase 1 kickoff)
- [ ] P2 myfund account + REST API key (USER action — unblocks holdings
      verification and endpoint-shape research)

## Phase 1 — Foundation

Goal: a runnable FastAPI app with config, secrets, DB, and admin auth —
the spine everything else plugs into.

- [ ] `docs/tech/architecture.md` — module layout, data flow, schema sketch,
      config design (written BEFORE code)
- [ ] ADRs 0001–0004: SQLite+WAL, token economy, Discord-first delivery,
      secrets encryption scheme
- [ ] Repo skeleton: `app/` package, `pyproject.toml`, ruff + pytest + tsc
      gates, `/health` endpoint
- [ ] Config layer: typed settings from env (`APP_`, `LLM_` prefixes),
      deployment-override semantics
- [ ] Secrets layer: encrypted-at-rest table (master key from env),
      write-only admin semantics, env-var precedence
- [ ] SQLite schema (WAL): sources, articles (dedupe, pub-vs-collection
      timestamps), symbols/watchlist, portfolios, holdings, P/L, briefings,
      secrets
- [ ] Admin auth: single admin, password from env var, session cookie

Exit criteria: app boots on a dev machine; `/health` green; secrets round-trip
(enter → masked → replace, value never returned); schema migrations run; all
gates pass on an empty-but-wired test suite.

## Phase 2 — Collectors

Goal: real data landing in SQLite on a schedule.

- [ ] GPW archive collector — XLS downloads (akcje/indeksy/ETF/obligacje),
      parse → daily prices table
- [ ] RSS pipeline — portal set per `sources-shortlist.md`; dedupe by
      URL-hash + title-similarity; store pub timestamp vs collection
      timestamp separately
- [ ] 🔍 myfund REST client — endpoint shapes researched once the API key
      exists; sync own portfolio + 8 public portfolios; holdings → DB
      (💰 holdings/P/L data feed — investor reviews the model)
- [ ] NBP collector — FX rates + reference rates
- [ ] APScheduler jobs wired in-process; per-source failure isolation,
      retry/backoff, run log table
- [ ] Symbol registry — dynamic tracked set (WIG20/80, GPW ETFs, US large
      caps incl. per-ticker Yahoo feeds)

Exit criteria: one full collection run populates prices + articles + portfolio
snapshots from every working source; failed source doesn't break the run;
collection state queryable in admin API.

## Phase 3 — AI intelligence

Goal: the product. Token-tiered analysis → daily briefing in Discord.

- [ ] 💰 Token-tier pipeline: rule-based pre-filter → cheap model triage →
      strong model synthesis; URL-hash content cache; batched summarization
- [ ] Company analysis path — driven by the admin-configurable company
      watchlist
- [ ] 💰 Portfolio intelligence: P/L computation from myfund holdings,
      buy/sell suggestion engine, long-term vs savings placement logic
- [ ] 💰 Bond buy/no-buy suggestion (community datasets, pinned) — LOW
      priority, last in phase
- [ ] Daily briefing composer → Discord webhook (daily-briefing channel);
      channel-specific formatting
- [ ] 💰 Investor agent reviews every suggestion template + placement rule
      BEFORE first generation run

Exit criteria: end-to-end run produces a daily briefing in a real Discord
channel from live collected data; token spend per briefing measured and
logged; every suggestion template has passed investor review; empty-data
days degrade gracefully (briefing says so, not silence).

## Phase 4 — Web surfaces

Goal: public showcase + admin config UI.

- [ ] Public landing (sanitized): sources used, fetchable-info highlights,
      public-portfolio briefings. NO strategy specifics. LinkedIn-facing.
- [ ] Admin config UI: AI tokens/models per task, spend dashboard, tracked
      portfolios + portals, company watchlist — all behind auth
- [ ] Admin secrets UX: add/replace/delete with masked display

Exit criteria: landing shows zero strategy specifics (checked against the
sanitization rule); admin can configure every tracked set and key without
touching code or DB directly.

## Phase 5 — Ops

Goal: deployed on SEOHost, updated by tag, observable.

- [ ] Passenger app packaging (SEOHost Python 3.13), static assets served
      by LiteSpeed
- [ ] CI gates → build → release artifact → FTP(S) upload-only deploy →
      smoke check `/health` (GitHub Actions — Q21, detail deferred "as we
      go"; port from ../NetVisor pipeline)
- [ ] Deploy protections: `data/`, `.env`, `logs/` never touched; rollback
      via release artifacts
- [ ] Run monitoring: collection failures, token spend anomalies, briefing
      silence alerts → Discord
- [ ] Subdomain marketmind.tomaszbyczek.pl + TLS via DirectAdmin (USER side)

Exit criteria: tag → deployed → smoke-green, verified end-to-end twice;
rollback drill executed once.

## Deferred (parked, not planned)

- Interactive dashboard (charts, company pages) — post-MVP
- Discord bot + community read-only channels + user chat — post-MVP
- Prediction ledger, RAG — post-MVP
- Bonds macro layer (world/Poland status → bonds vs stocks) — Q25, low
  priority
- OKI live tracking — 2027-01-01 launch
- US market breadth beyond popular large caps — on demand
