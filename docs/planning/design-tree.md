# MarketMind — Design Tree

Grilling session state (2026-11-29). Every decision branches into the decisions
hanging off it. ✅ = settled, ❓ = open (owner: user), 🔍 = fact (verified by research).

## Tree

```
MarketMind (repo Byku98/MarketMind, GitHub — name kept per user)
├── Identity
│   ├── ✅ Name: tool + repo = MarketMind (github.com/Byku98/MarketMind);
│   │   public URL = marketpulse.tomaszbyczek.pl. Split is intentional (Q28).
│   ├── ✅ Purpose: AI-powered financial market intelligence — saves the user time:
│   │   briefings on stocks/ETFs/bonds behavior instead of 8h of web reading
│   └── ✅ Q2 Primary user: personal tool, NO app auth for end users in MVP.
│       Post-MVP community layer lives in Discord: bots post to read-only
│       channels, users chat in open channels. App gains ONE admin login (Q26).
├── Investment focus
│   ├── ✅ Q7 Market scope: Poland (WIG20/WIG80 stocks, GPW ETFs, WIG indices)
│   │   + US popular large caps (mega-cap tech now). Composition is DYNAMIC —
│   │   the system must track changes in what is popular over time.
│   │   ETF analytics: WIG80, Nasdaq, emerging markets, core, min-volatility.
│   ├── ✅ Q8 Account model: two tiers — long-term (IKE/IKZE wrappers) vs
│   │   savings (3–12 months horizon, ETFs/stocks). App SUGGESTS placement:
│   │   which buys belong in long-term wrappers, which stay liquid.
│   │   ✅ PLUS buy/sell suggestions driven by the myfund wallet: what the
│   │   user actually bought + live profit/loss tracking feed the suggestion
│   │   engine. Polish treasury bonds: buy/no-buy suggestions included (macro
│   │   layer low priority — see Q25). Investment logic vetted by the
│   │   `investor` agent (20y experience) — see Agent team.
│   └── 🔍 Accounts: IKE 28 260 PLN/2026, IKZE 11 304 / 16 956 JDG,
│       OKI launches 2027-01-01 (Belka-exempt, no cap) → live tracking deferred
├── Data sources (🔍 verified 2026-11-27 unless noted)
│   ├── Market data: GPW "Archiwum notowań" free XLS (akcje/indeksy/ETF/obligacje);
│   │   stooq bot-blocked (PoW) — not used; NBP free FX/rates API
│   ├── News RSS (live-verified): bankier.pl, parkiet.com, money.pl,
│   │   strefainwestorow.pl; stockwatch.pl has NO feed and bot-blocks.
│   │   ✅ Which portals to track = curated shortlist built by research
│   │   (market-scout agent), configurable in admin page (Q14)
│   ├── myfund.pl: official REST API https://myfund.pl/API/v1 (key, beta,
│   │   read-only, 5-min cache) → ✅ Q9 in-app source. Public portfolios
│   │   (portfele publiczne) = track what other investors do + mirror our own
│   │   buys. ✅ Curated "GOOD portfolios" shortlist — researched, locked-in
│   │   defaults, configurable in admin page. MCP https://myfund.pl/mcp/
│   │   (OAuth/DCR, Basic+ subscription) = dev-phase agent tool only.
│   └── ✅ Q25 Treasury bonds + macro: community datasets (0xbartix/portfel-dane,
│       obrotomierz/obligacje-skarbowe, pinned) + web-sourced macro context
│       (world + Poland status → bonds vs stocks behavior). LOW PRIORITY —
│       after the core pipeline works.
├── AI layer
│   ├── ✅ Q12 Provider: fully configurable via deployment env/config
│   │   (provider, baseURL, API key, model per task). OpenRouter first.
│   └── ✅ Q13 Token economy = HARD INVARIANT: tiered models (cheap triage /
│       strong synthesis), rule-based pre-filtering before any LLM call,
│       URL-hash content caching, batched summarization (N articles per call)
├── Architecture
│   ├── ✅ Q10 Single FastAPI app + in-process APScheduler (shared hosting —
│   │   no Docker, no separate worker)
│   ├── ✅ Q18 DB: SQLite (WAL), schema written Postgres-migratable
│   ├── ✅ Q19 Frontend: TypeScript + Vite + React, static export served by
│   │   LiteSpeed; charts = TradingView Lightweight Charts (dashboard phase).
│   │   Delivery split:
│   │   • Public page (no login): shows ONLY sources used, cool fetchable
│   │     info, briefings derived from checked public myfund portfolios —
│   │     recruiter-facing showcase ("whoa nice tool"). NO specific details.
│   │   • Admin config page (✅ Q26 auth: single admin, password in env var,
│   │     session cookie): AI tokens/models per task, spend tracking, which
│   │     myfund portfolios + portals to track, AND the COMPANY WATCHLIST —
│   │     which companies to fetch detailed info for, beyond the global
│   │     market check.
│   │   • Full details (charts, company/portfolio analysis) = DISCORD ONLY,
│   │     split by channels. Interactive dashboard deferred.
│   └── ✅ Q14 MVP cut:
│       • Collectors: GPW XLS, RSS pipeline (dedupe, pub-vs-collection
│         timestamps), myfund REST sync (own + public portfolios), NBP
│       • AI: token-tiered pipeline, company analysis, daily briefing →
│         Discord webhook
│       • Portfolio: long-term vs savings tiers, buy-placement suggestions,
│         bond buy suggestions (low priority)
│       • Web: public landing (sanitized) + admin config page
│       • Deferred: interactive dashboard, Discord bot + community channels,
│         prediction ledger, RAG, OKI live tracking (2027)
│   ├── ✅ Secrets & API keys (decided 2026-11-29): secrets table encrypted
│   │   at rest — master key comes from an env var, never from the DB.
│   │   Entered once via admin panel, then write-only: admin sees a masked
│   │   hint (last 4 chars), can replace/delete but NEVER view the value;
│   │   API responses never return it. Env vars take precedence for deploy
│   │   override (myfund REST key, Discord webhook, LLM keys all live here).
│   └── ✅ Agent team (Phase 0): `marketmind` = primary developer agent
│       (builds the tool, orchestrates); `market-scout` = source researcher
│       (read-only); `investor` = 20y-experience investor reviewing all
│       money logic (buy/sell, placement, P/L, bonds-vs-stocks) with
│       risk-first pushback. Developer and investor talk via the main
│       session; all spin subagents as needed.
├── Delivery channels
│   ├── ✅ Discord = PRIMARY intelligence channel. ✅ Q22 v1 = plain webhooks
│   │   into channels of a server THE USER MUST CREATE (none exists yet).
│   │   Bot + read-only channels + user chat = post-MVP community layer.
│   └── ✅ Public web landing = sanitized showcase / LinkedIn pointer only
├── Deployment (NetVisor principle, verified in ../NetVisor 2026-11-27)
│   ├── 🔍 Host: SEOHost.pl shared hosting, DirectAdmin, LiteSpeed + Passenger
│   │   (Python 3.13) — NOT VPS/Docker in prod
│   ├── 🔍 Pipeline: gates (ruff+pytest+tsc) → build → release → FTP(S)
│   │   upload-only deploy (never delete data/, .env, logs) → manual
│   │   DirectAdmin restart → smoke check (/health); tag = release button
│   ├── ✅ Q17 Same principle for MarketMind (subdomain
│   │   marketmind.tomaszbyczek.pl — renamed from marketpulse, matches tool
│   │   name). Public page = portfolio showcase: README + last updates, NO specifics
│   │   (LinkedIn-facing). Target intel lives in Discord, not the web.
│   ├── ✅ Q20 Repo: GitHub https://github.com/Byku98/MarketMind (NOT GitLab),
│   │   name kept, solo (user + agent collaborator)
│   └── ❓ Q21 CI: port NetVisor pipeline to GitHub Actions — deferred,
│       "we'll see as we go"
└── Build order → detailed plan with exit criteria lives in
    │   `docs/tech/roadmap.md` (the plan; update statuses there)
    ├── Phase 0: workspace agents/subagents + skills (myfund MCP wiring,
    │   market-source-research), repo conventions — DONE except glossary,
    │   ADRs, myfund key
    ├── Phase 1: foundation (architecture doc, FastAPI, secrets, SQLite, admin auth)
    ├── Phase 2: collectors (GPW XLS, RSS pipeline, myfund REST sync, NBP)
    ├── Phase 3: AI intelligence (token-tiered pipeline, company analysis,
    │   daily briefing → Discord webhook)
    ├── Phase 4: web surfaces (sanitized landing + admin config UI)
    ├── Phase 5: ops (Passenger packaging, CI/deploy, monitoring)
    └── Deferred: dashboard, Discord bot/community, prediction ledger, RAG,
        bonds macro layer (Q25 low priority), OKI live (2027)
```

## Open questions (current frontier)

**Tree closed 2026-11-29 — all decision branches settled.** Remaining items
are deferrals and user actions, not open decisions:

- ⏸ **Q21** — CI pipeline port to GitHub Actions: deferred ("we'll see as we go")
- 👤 **User action** — create Discord server + `daily-briefing` webhook
  (channel structure proposed; blocker for Phase 3 E2E only)
- 👤 **User action** — myfund account + REST API key (unblocks holdings
  verification + endpoint-shape research)

## Vision-doc revisions owed (once questions close)

The ChatGPT doc assumes VPS + Docker Compose + separate worker + Postgres/Supabase
+ GitHub Actions SSH. Reality: SEOHost shared hosting, single Passenger app,
in-process scheduler, SQLite, FTP-only CI deploy. Rewrite doc sections 2, 5 (DB),
7 (deployment), 10 (roadmap). NEW: doc assumes web dashboard as core channel —
replace with Discord-first delivery + sanitized public landing.

## Research sources

- myfund MCP launch thread: myfund.pl forum topic 7307 (2026-11-25, active)
- myfund public portfolios: myfund.pl `?raport=ListaPortfeliPublicznych`
- IKE limits: gov.pl/web/rodzina/ike-limit-wplat; IKZE: gov.pl/web/rodzina/ikze-limit-wplat
- OKI: gov.pl/web/finanse/osobiste-konta-inwestycyjne; analizy.pl explainer
- stooq status: api-evangelist/stooq; live PoW challenge verified 2026-11-27
- Community bond data: github.com/0xbartix/portfel-dane
