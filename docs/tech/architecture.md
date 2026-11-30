# MarketMind — Architecture

Status: Phase 1 baseline (2026-11-30). Written before code, per roadmap 1.1.
Decisions referenced here are settled in `docs/planning/design-tree.md` and
recorded in `docs/adr/0001–0006`. This doc describes the MVP build.

## 1. Shape

One FastAPI app, one process. SQLite (WAL) beside it. In-process APScheduler.
Frontend is a separate static export (Vite + React) served by LiteSpeed —
it talks to the same app over HTTP. Deployment: SEOHost shared hosting,
Passenger boots the app via a WSGI shim (ADR 0006); no Docker, no workers,
no second service. Full intelligence goes to Discord; the public web is a
sanitized showcase (ADR 0003).

```
┌──────────────────────────── single process ────────────────────────────┐
│                                                                        │
│  APScheduler ──► collectors ──► SQLite (WAL) ◄── admin/settings        │
│                     │                │                                │
│                     ▼                ▼                                │
│                 raw cache ──► AI pipeline (token-tiered, ADR 0002)     │
│                                      │                                 │
│                                      ▼                                 │
│                              briefing builder ──► Discord webhook      │
│                                                                        │
│  FastAPI HTTP: /health  /api/public/* (sanitized)  /admin/* (auth)     │
└────────────────────────────────────────────────────────────────────────┘
       ▲                                    ▲
       │ static export (Vite/React)         │ webhooks
   LiteSpeed                            Discord server
```

## 2. Module map

```
app/
├── main.py            # FastAPI factory; boots config → db → scheduler
├── config/            # pydantic-settings; env > secrets DB > default (1.4)
│   └── settings.py    # prefixes APP_*, LLM_*, DISCORD_*; fail-fast validation
├── db/                # connection mgmt + migrations (ADR 0001/0005)
│   ├── connection.py  # sqlite3 + WAL pragma on every connection
│   ├── migrate.py     # versioned SQL runner, schema_version table
│   └── migrations/    # numbered .sql files
├── secrets/           # encrypted secrets service (ADR 0004, task 1.5)
│   ├── crypto.py      # Fernet/AES-GCM; master key from SECRET_MASTER_KEY
│   └── service.py     # set/get/mask/delete; env override at read time
├── collectors/        # one module per source; failure-isolated (2.1–2.4)
│   ├── gpw_xls.py     # daily XLS archives → prices
│   ├── rss.py         # portal feeds → articles (url_hash dedupe)
│   ├── myfund.py      # REST v1 client → portfolios/holdings (verified 2.3)
│   └── nbp.py         # daily FX table → fx_rates
├── scheduler/         # APScheduler wiring, job registry, run log (2.5–2.6)
├── ai/                # token-tiered pipeline (Phase 3)
│   ├── budget.py      # the ONLY gateway to LLM clients; pre-filter + tiers
│   ├── pipeline.py    # triage → synthesis stages
│   └── analysis.py    # company analysis, suggestions (investor-reviewed)
├── briefing/          # daily briefing assembly + Discord webhook client (3.x)
├── admin/             # auth (1.7) + admin API (config, secrets, tracked sets)
└── web/               # sanitized public API (Phase 4)
frontend/              # Vite + React static export (Phase 4)
```

Dependency rule: collectors/ai/briefing read config and secrets only through
`config/` and `secrets/` — never env lookups in place. `ai/budget.py` is the
single gateway to any model client; nothing else imports an LLM SDK.

## 3. Data flow (daily cycle)

1. **Collect** (post-close ~17:30 CET, staggered): GPW XLS → `prices`;
   RSS portals → `articles`; myfund REST → `portfolios`/`holdings` snapshot;
   NBP FX → `fx_rates`. Each collector isolated: one failure never blocks
   the rest; every run appends a `job_runs` row.
2. **Pre-filter** (rule-based, zero tokens): new articles scored by source
   weight + ticker match + recency; URL-hash and content-hash dedupe.
3. **Triage** (cheap model, batched): classify/score the pre-filtered set;
   summaries batched N-per-call; results cached.
4. **Synthesize** (strong model, pre-filtered + triaged input only):
   company watchlist analysis, portfolio-informed observations.
5. **Briefing**: template assembly from live data + synthesis output;
   empty day degrades with a stated reason (never silent). → Discord
   webhook; cost rows land in `llm_calls`.
6. **Web**: public endpoints derive from public-portfolio data only.

## 4. DB sketch (ADR 0001; full DDL in 1.6)

```
schema_version(version PK, applied_at, checksum)
sources(id PK, kind, name, url, active, config_json)
articles(url_hash PK, source_id FK, title, url, published_at,
         collected_at, content_hash, triage_json, analysis_json)
symbols(id PK, ticker, exchange, name, active)         -- dynamic registry
portfolios(id PK, source, external_id, name, tier,      -- tier: long/savings
           base_currency, last_synced_at)
holdings(id PK, portfolio_id FK, ticker, units, avg_cost,
         currency, as_of, raw_json)
prices(id PK, ticker, exchange, date, close, currency,
       source)                                          -- GPW + embedded
fx_rates(id PK, date, base, quote, rate, source)        -- USD/PLN, EUR/PLN
briefings(id PK, date, channel, payload_json, status, reason_if_empty)
llm_calls(id PK, task, model, tokens_in, tokens_out, cost_est, created_at)
job_runs(id PK, job, started_at, finished_at, status, counts_json, error)
secrets(name PK, ciphertext, hint, updated_at)
settings(key PK, value_json, updated_at)                -- admin-managed knobs
```

All timestamps ISO-8601 TEXT (UTC), explicit INTEGER PKs, no SQLite-only
types — Postgres migration stays mechanical (ADR 0001).

## 5. Config keys & precedence

Precedence (highest wins): **env var → secrets DB → default** (1.4).
Boot validation fails fast with ONE error listing every missing required key.

| Key | Where | Purpose |
|---|---|---|
| `APP_ENV` | env | local / prod |
| `APP_ADMIN_PASSWORD` | env | admin login (1.7) |
| `SECRET_MASTER_KEY` | env | unlocks secrets table (ADR 0004) |
| `APP_DB_PATH` | env, default `data/marketmind.db` | DB location |
| `MYFUND_API_KEY` | secrets DB (bootstrap: env) | REST v1 auth (2.3) |
| `DISCORD_DAILY_BRIEFING_WEBHOOK` | secrets DB (bootstrap: env) | briefing delivery |
| `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_API_KEY` | secrets DB / env | OpenRouter first (Q12) |
| `LLM_MODEL_TRIAGE`, `LLM_MODEL_SYNTH` | settings DB (admin-editable) | per-task models (Q13) |
| `APP_*` | env | the rest; secrets never have defaults |

## 6. Secrets flow (ADR 0004)

```
write:  admin UI → POST /admin/secrets {name, value}
        → service.encrypt(value, master key) → secrets row (ciphertext, hint)
        → response: {name, hint} only — value never echoed
read:   internals → secrets.get(name) → env var if set, else decrypt DB row
rotate: replace via admin UI (old ciphertext deleted) or env override at deploy
```

Masked hint = last 4 chars only. Bootstrap path (now → Phase 4): values live
in server-side `.env`; cutover task 4.5 migrates them into the DB.

## 7. Scheduler job registry (2.5)

| Job | Trigger | Notes |
|---|---|---|
| `gpw_xls_daily` | cron ~17:40 CET Mon–Fri | per-file checksum; holiday-aware |
| `rss_poll` | interval per portal (30–120 min, jittered) | per-source isolation |
| `myfund_sync` | daily ~18:30 CET | 5-min server cache → poll floor 5 min |
| `nbp_fx_daily` | daily ~13:00 CET (table A publish) | |
| `briefing_daily` | cron (evening) | reads `job_runs`; degrades loudly |
| `stale_source_check` | daily | no data N days → flag + briefing note |

Registry = declarative table in `scheduler/`; each run → `job_runs` row
(status, counts, duration, error). One collector's exception never kills the
run (2.5).

## 8. API surface draft

- `GET /health` — DB ping + secrets self-test (decrypt probe). No auth.
- `POST /admin/login`, `POST /admin/logout` — session cookie (itsdangerous,
  TTL); rate-limited login; all `/admin/*` behind auth middleware (1.7).
- `/admin/secrets` — list (name+hint) / set / delete. Write-only values.
- `/admin/settings` — tracked sets (portfolios, portals, symbols), company
  watchlist, per-task models. `/admin/spend` — from `llm_calls`.
- `/admin/jobs` — `job_runs` inspection, manual trigger.
- `/api/public/*` — sanitized showcase endpoints (Phase 4): sources in use,
  public-portfolio briefings. Reads ONLY public-derived tables — no code
  path to holdings/suggestions (ADR 0003). Sanitization asserted by tests (4.3).

## 9. Testing stance (minimal, high-signal)

Guards per AGENTS.md: app boot, `/health`, secrets round-trip + wrong-key
failure, migration cleanliness (fresh + upgrade, twice), collector failure
isolation, briefing-not-silent, sanitization of public endpoints, no
unfiltered input to a strong model. Nothing else — a test earns its place by
catching a real failure mode or it gets deleted.
