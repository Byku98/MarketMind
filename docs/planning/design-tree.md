# MarketMind — Design Tree

Grilling session state (started 2026-11-29; **multi-tenant pivot 2026-12-23**).
Every decision branches into the decisions hanging off it. ✅ = settled,
❓ = open (owner: user), 🔍 = fact (verified by research), ⏸ = deferred.

## Tree

```
MarketMind (repo Byku98/MarketMind, GitHub — name kept per user)
├── Identity
│   ├── ✅ Name: tool + repo = MarketMind (github.com/Byku98/MarketMind);
│   │   public URL = marketmind.tomaszbyczek.pl (Q28).
│   ├── ✅ Purpose: AI-powered financial market intelligence — saves time:
│   │   briefings on stocks/ETFs/bonds behavior instead of 8h of web reading
│   └── ✅ Multi-tenant invite-only Discord app (pivot 2026-12-23; ADR 0007):
│       owner = subscriber #1 with owner role; subscribers invited by owner
│       (invite → role → bot provisions private category). Multi-tenant data
│       model from day 1. NO web end-user auth, NO admin panel — Discord is
│       the only interaction surface. Self-serve signup, billing, quotas
│       ⏸ deferred backlog (#68/#69). Output language per subscriber PL/EN
│       (commands stay English). Shared group channels in scope, design later.
├── Investment focus
│   ├── ✅ Q7 Market scope: Poland (WIG20/WIG80 stocks, GPW ETFs, WIG indices)
│   │   + US popular large caps; dynamic composition tracked over time;
│   │   ETF analytics; crypto = fixed #crypto placeholder only ("under
│   │   construction", no data; sourcing ⏸ #70)
│   ├── ✅ Q8 Account model: two tiers — long-term (IKE/IKZE) vs savings
│   │   (3–12 months), wrappers IKE/IKZE/OKI; uptake default = regular
│   │   taxable purchase when wrapper omitted. App suggests placement, buy/sell
│   │   from actual holdings, P/L tracking. Polish treasury bonds low priority.
│   │   Money logic vetted by `investor` agent.
│   └── 🔍 Accounts: IKE 28 260 PLN/2026, IKZE 11 304 / 16 956 JDG, OKI
│       launches 2027-01-01 (live tracking deferred to 2027)
├── Data sources (🔍 verified 2026-11-27 unless noted)
│   ├── Market data: GPW "Archiwum notowań" free XLS (akcje/indeksy/ETF/
│   │   obligacje); stooq bot-blocked; NBP free FX/rates API
│   ├── Symbol registry (Phase 2.0, #10, agreed 2026-12-30): canonical
│   │   `symbols(ticker, exchange)` with short exchange namespaces `GPW`/`US`
│   │   (not MIC); per-source `symbol_mappings` (exact lookup, unmapped rows
│   │   skipped); dynamic index/ETF composition history in
│   │   `symbol_constituents` (valid_from/valid_to). Detail:
│   │   docs/tech/symbol-registry.md
│   ├── News RSS (live-verified): bankier.pl, parkiet.com, money.pl,
│   │   strefainwestorow.pl + staggered set in sources-shortlist.md.
│   │   ✅ Relevance = investing/finance including country & global macro
│   │   news (rates, CPI, politics, geopolitics) as market-mood input.
│   │   Feed relevance filtering at ingest; off-topic USER INSTRUCTIONS are
│   │   refused by triage, feeds themselves are not rejected.
│   ├── Source catalog (pivot 2026-12-23): two states — ✅ approved (opt-in per
│   │   subscriber; fetched only while ≥1 subscriber opts in) vs ✅
│   │   default-checked (fetched every cycle). Shared global fetch/cache by
│   │   URL hash; per-subscriber filtered views. New URL requests via
│   │   #requests thread; owner approves/denies; owner promotes to
│   │   default-checked.
│   ├── myfund.pl: ✅ VERIFIED LIVE 2026-11-30. REST API v1 (key query param,
│   │   `.php` paths, read-only, 5-min cache); official MCP verified live
│   │   (OAuth/DCR/PKCE, 14 tools) — candidate for money-logic tier.
│   │   Public portfolios only reachable via in-app subscription (untested,
│   │   #46). ✅ Per-subscriber linking: OAuth primary + modal API-key
│   │   fallback encrypted per subscriber; multiple wallets aggregated;
│   │   owner key in server env. Manual /purchase ledger until linked, then
│   │   obsolete. #investors tracks tracked public portfolio diffs.
│   └── ✅ Q25 Treasury bonds + macro: community datasets + web-sourced macro
│       context. LOW PRIORITY after core pipeline.
├── AI layer
│   ├── ✅ Q12 Provider: fully configurable via deployment env/config file
│   │   (provider, baseURL, API key, model per task). OpenRouter first.
│   │   All tokens/LLMs/models/MCPs/secrets from server env/config file only
│   │   (ADR 0008, no admin panel).
│   ├── ✅ Q13 Token economy = HARD INVARIANT: tiered models (cheap triage /
│   │   strong synthesis), rule-based pre-filtering before any LLM call,
│   │   URL-hash content caching, batched summarization. Config agent on
│   │   Discord also triaged first; per-subscriber spend logged.
│   └── ✅ Runtime agents (pivot 2026-12-23): one shared stateless pipeline
│       (collect → filter → triage → per-subscriber relevance/routing →
│       synthesis); each subscriber = stored agent profile (no per-user
│       persistent processes); major agent = orchestrator; investor gate =
│       build-time review of templates/rules + runtime analysis prompts over
│       prefiltered input, rationale + downside required.
├── Architecture
│   ├── ✅ Q10 Single FastAPI app + in-process APScheduler (shared hosting)
│   ├── ✅ Q18 DB: SQLite (WAL), schema Postgres-migratable, multi-tenant ids
│   │   from day 1 (subscriber/agent profiles, per-user ledgers/logs)
│   ├── ✅ Q19 Frontend: TypeScript + Vite + React static export (LiteSpeed)
│   │   — PUBLIC SANITIZED SHOWCASE ONLY. No admin UI/login (ADR 0008).
│   │   Showcase: sources, capability highlights, collected-data stats,
│   │   public-portfolio briefings. Full details = Discord only.
│   │   Shared server channels: #howto (manual), #requests (source/portfolio
│   │   requests in threads; owner approves). Per-subscriber private category
│   │   with fixed bot-provisioned channels (users cannot add/remove/rename):
│   │   #assistant, #purchased, #stocks, #etfs, #bonds, #crypto (placeholder),
│   │   #investors, #daily. Routing is system-owned.
│   ├── ✅ Q14 MVP cut (updated 2026-12-23): collectors + token-tiered
│   │   pipeline + Discord slash-command config + per-subscriber channels +
│   │   private/public portfolio views + public showcase. Deferred:
│   │   dashboard, full Discord community layer, prediction ledger, RAG, OKI,
│   │   billing/quotas, crypto data, shared group channel design.
│   ├── ✅ Q26 (superseded by ADR 0008): no admin panel, no admin login.
│   │   Operator config lives in server env/config file (secrets, tokens,
│   │   LLMs, models, MCPs). Per-subscriber myfund credentials encrypted,
│   │   write-only (reuse secrets service, master key env-only).
│   │   Discord interaction = slash commands + modals + buttons over HTTP
│   │   interactions endpoint (signature verified; deferred ack ≤3s; no
│   │   Gateway websocket). Config agent: triage gate → proposed diff →
│   │   author-only approval (15 min expiry) → apply + audit. Secrets refused
│   │   in ordinary input.
│   └── ✅ Agent team: `marketmind` primary dev; `market-scout` read-only
│       source researcher; `investor` risk-first money-logic reviewer;
│       `reviewer` read-only pre-merge gate.
├── Delivery channels
│   ├── ✅ Discord = PRIMARY and ONLY interaction surface (ADR 0007):
│   │   per-subscriber private fixed channels + shared #howto/#requests.
│   │   #purchased = holdings, P/L, hold/sell (rationale + downside);
│   │   #stocks/#etfs/#bonds = tracked non-owned symbols by asset class
│   │   (#watched dropped); #daily = market overview + macro mood briefing
│   │   (#35 composer) AND daily gains/losses summary from myfund wallets
│   │   (or manual ledger) [settled 2026-12-31]; #investors = tracked public portfolio
│   │   diffs. Free beta, invite-only.
│   └── ✅ Public web landing = sanitized showcase / LinkedIn-facing only
│       (ADR 0003 read-model guarantee; collected-data stats allowed).
├── Deployment (NetVisor principle, verified in ../NetVisor 2026-11-27)
│   ├── 🔍 Host: SEOHost.pl shared hosting, DirectAdmin, LiteSpeed + Passenger
│   ├── 🔍 Pipeline: gates (ruff+pytest+tsc) → build → release → FTP(S)
│   │   upload-only deploy (never touch data/, .env, logs) → manual
│   │   DirectAdmin restart → smoke check (/health); tag = release button
│   ├── ✅ Q17 Same principle for MarketMind (marketmind.tomaszbyczek.pl;
│   │   TLS/subdomain user action #48 — prerequisite for live Discord
│   │   interactions endpoint).
│   ├── ✅ Q20 Repo: GitHub Byku98/MarketMind, solo (user + agent)
│   └── ⏸ Q21 CI: port NetVisor pipeline to GitHub Actions — deferred
└── Build order → detailed plan with exit criteria in `docs/tech/roadmap.md`
    ├── Phase 0: workspace/research — done except glossary (#1)
    ├── Phase 1: foundation — DONE 2026-11-30 (admin auth 1.7 retired by
    │   ADR 0008; secrets service retained for per-subscriber myfund creds)
    ├── Phase 2: collectors (#50, sub-issues #10–#16)
    ├── Phase 3: AI intelligence (#17, sub-issues #28–#36)
    ├── Phase 4: web surfaces — public sanitized showcase only (#18, #37,
    │   #39, #40, #21; #38 admin UI closed)
    ├── Phase 5: ops (#19, sub-issues #41–#44; #48 user-side)
    ├── Phase 6: Discord multi-tenant interface (#57, sub-issues #58–#67)
    └── Deferred backlog (#20 + #68–#71): dashboard, Discord community
        extras, prediction ledger, RAG, bonds macro layer, OKI live (2027),
        billing/quota enforcement, crypto sourcing, fetch optimization
```

## Workflow decisions

- **Workflow decision (2026-12-15):** issue-first NetVisor delivery workflow:
  labeled GitHub issue + project item; pushed short-lived branch; reviewed
  squash-merge to `main`; local branch deleted; semver tag = release trigger
  with approval required for production/demo-facing tags/pushes; SEOHost
  Passenger FTP(S) upload + manual DirectAdmin restart.
- **Pivot (2026-12-23):** grilling closed for multi-tenant Discord pivot;
  ADRs 0007 (amends 0003) and 0008 (supersedes 0004); roadmap Phase 4
  re-scoped, Phase 6 added; shared group channels design deferred to a later
  discussion (#66).

## Open questions (current frontier)

All grilling branches closed for the pivot. Remaining items are verification
debts and user actions, not open product decisions:

- ⏸ **Q21** — CI pipeline port to GitHub Actions: deferred ("we'll see as we go")
- ✅ **User actions cleared 2026-11-30** (myfund API key, Discord webhook/MCP
  connected); rotation re-scoped at 4.5 (#21) to env hygiene.
- 👤 **User actions pending** (#24 umbrella): #45 revoke broad classic PAT,
  #46 subscribe to one shortlist public portfolio (also gates #investors data
  path #64), #47 local folder rename, #48 TLS + subdomain (prerequisite for
  Discord interactions endpoint).
- 🔍 **Verification debts:** myfund OAuth public HTTPS redirect for
  per-subscriber linking; myfund public portfolio holdings path (#46 untested);
  Discord server/bot setup (owner side).

## Vision-doc revisions owed

The ChatGPT doc assumes VPS + Docker Compose + separate worker + Postgres/
Supabase + GitHub Actions SSH + web dashboard as core channel. Reality:
SEOHost shared hosting, single Passenger app, in-process scheduler, SQLite,
FTP-only CI deploy, Discord-interactive multi-tenant interface with no admin
panel, and a sanitized public showcase. Rewrite doc sections 2, 5, 7, 10 (#25).

## Research sources

- myfund MCP launch thread: myfund.pl forum topic 7307 (2026-11-25, active)
- myfund public portfolios: myfund.pl `?raport=ListaPortfeliPublicznych`
- IKE limits: gov.pl/web/rodzina/ike-limit-wplat; IKZE: gov.pl/web/rodzina/ikze-limit-wplat
- OKI: gov.pl/web/finanse/osobiste-konta-inwestycyjne; analizy.pl explainer
- stooq status: api-evangelist/stooq; live PoW challenge verified 2026-11-27
- Community bond data: github.com/0xbartix/portfel-dane
- Discord interactions: HTTP interaction endpoint + signature verification;
  slash commands / modals / message components (checked 2026-12-23)
- Shared-hosting constraint: LiteSpeed WebSocket proxying exists, but
  Passenger/LiteSpeed shared processes idle out — persistent Gateway socket
  not reliable; slash-command HTTP interactions preferred (checked 2026-12-23)
