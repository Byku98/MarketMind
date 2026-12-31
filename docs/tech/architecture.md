# MarketMind — Architecture

Status: Phase 1 baseline (2026-11-30); revised by the 2026-12-23 multi-tenant
Discord pivot (ADR 0007, ADR 0008). Decisions live in
`docs/planning/design-tree.md`; ADRs in `docs/adr/`. This doc describes the
MVP build.

## 1. Shape

One FastAPI app, one process. SQLite (WAL) beside it. In-process APScheduler.
Frontend is a separate static export (Vite + React) served by LiteSpeed — it
talks to the same app over HTTP and is the **public sanitized showcase only**
(no admin UI, no login). Deployment: SEOHost shared hosting, Passenger boots
the app via a WSGI shim (ADR 0006); no Docker, no workers, no second service.

Discord is the only interaction surface (ADR 0007): slash commands / modals /
buttons arrive as signed HTTP interactions at the FastAPI app; the bot posts
per-subscriber updates through Discord's REST API. No Gateway websocket, no
message-content intent. Full intelligence goes to per-subscriber Discord
channels; the public web is a sanitized showcase (ADR 0003).

```
┌──────────────────────────── single process ────────────────────────────┐
│                                                                        │
│  APScheduler ──► collectors ──► SQLite (WAL) ◄── source catalog (DB)   │
│  (shared fetch/cache)              │                                   │
│                                    ▼                                   │
│                    AI pipeline (token-tiered, ADR 0002)                 │
│                    triage → per-subscriber routing → synthesis          │
│                                    │                                   │
│                                    ▼                                   │
│                 briefing/composer ──► Discord bot REST ──► channels    │
│                                                                        │
│  FastAPI HTTP: /health  /api/public/* (sanitized)                      │
│                POST /discord/interactions (signature-verified)         │
└────────────────────────────────────────────────────────────────────────┘
       ▲                                    ▲ /               │
       │ static export (Vite/React)         │ slash cmds      │ posts
   LiteSpeed                            Discord server ◄──────┘
```

## 2. Module map

```
app/
├── main.py            # FastAPI factory; boots config → db → scheduler
├── config/            # pydantic-settings; env/config file only (ADR 0008)
│   └── settings.py    # prefixes APP_*, LLM_*, DISCORD_*, MYFUND_*; fail-fast
├── db/                # connection mgmt + migrations (ADR 0001/0005)
│   ├── connection.py  # sqlite3 + WAL pragma on every connection
│   ├── migrate.py     # versioned SQL runner, schema_version table
│   └── migrations/    # numbered .sql files
├── secrets/           # encrypted secrets service (ADR 0004; ADR 0008 scope)
│   ├── crypto.py      # Fernet/AES-GCM; master key from SECRET_MASTER_KEY
│   └── service.py     # per-subscriber myfund credential storage only
├── collectors/        # one module per source; failure-isolated (2.1–2.4)
│   ├── orchestration.py # collected-today/stale status + full cycle (2.6)
│   ├── bonds.py       # official offer pages + pinned community + NBP/GUS (3.7)
│   ├── gpw_xls.py     # daily XLS archives → prices (xlrd BIFF8; 2.1)
│   ├── rss.py         # portal/source feeds → articles (feedparser; 2.2)
│   │                  # + readability content cache in articles summary/content
│   ├── myfund.py      # REST v1 client → own wallets/holdings snapshots (2.3)
│   └── nbp.py         # NBP table A FX reference rates → fx_rates (2.4)
├── scheduler/         # APScheduler wiring, job registry, run log (2.5–2.6)
├── discord/           # Phase 6: interactions endpoint, commands, provisioning
│   ├── interactions.py# signature verification, 3s ack, deferred follow-up
│   ├── commands.py    # /track /purchase /source /investor /myfund /settings
│   ├── config_agent.py# triage gate → proposed diff → approval → audit
│   ├── provisioning.py# private category + fixed channels per subscriber
│   └── delivery.py    # bot REST client → per-subscriber channels
├── ai/                # token-tiered pipeline (Phase 3)
│   ├── prefilter.py   # zero-token rules engine + verdict audit (3.1)
│   ├── budget.py      # the ONLY gateway to LLM clients (triage/synthesis) + cost log
│   ├── triage.py      # cheap-model batched triage of kept articles (3.2)
│   ├── synthesis.py   # strong model market/company synthesis + TTL cache (3.3)
│   ├── content_cache.py # URL-hash summary cache + hit-rate stats (3.4)
│   ├── pipeline.py    # triage → synthesis stages
│   ├── profiles.py    # per-subscriber agent profiles (shared pipeline)
│   └── analysis.py    # company analysis, suggestions (investor-reviewed)
├── briefing/          # daily briefing assembly + routing (3.x)
│   └── composer.py    # per-channel briefing payloads + empty-day reasons (3.8)
├── portfolio/         # owner portfolio money logic (Phase 3.5–3.6)
│   ├── pl.py          # investor-approved snapshot unrealized P/L engine (3.5)
│   ├── format.py      # PL/EN P/L wording for #purchased/#daily
│   └── suggestions.py # deterministic review-candidate screening engine (3.6)
├── bonds/             # treasury savings bond screening note (3.7)
│   └── note.py        # three-state first-period note + wording + snapshots
├── web/               # sanitized public API (Phase 4)
└── (admin/ removed)   # Phase 1 admin auth/UI retired by ADR 0008
frontend/              # Vite + React static export - public showcase only
```

Dependency rule: collectors/ai/briefing/discord read config and secrets only
through `config/` and `secrets/` — never env lookups in place. `ai/budget.py`
is the single gateway to any model client; nothing else imports an LLM SDK.

## 3. Data flow (daily cycle)

1. **Collect** (collector-specific schedules — see §7): GPW XLS after close
   (~18:15 Europe/Warsaw Mon–Fri) → `prices`; RSS feeds hourly → `articles`;
   NBP FX ~13:00 Europe/Warsaw → `fx_rates`; myfund REST ~18:30 →
   wallets/`holdings` snapshot. Shared global fetch/cache by URL hash;
   **approved** sources
   fetch only while ≥1 subscriber opts in, **default-checked** sources every
   cycle. Each collector isolated; every run appends a `job_runs` row.
2. **Pre-filter** (rule-based, zero tokens): pending articles scored by source
   weight + whole-word keyword/macro weights + stock-symbol token match +
   recency; dedupe is oldest-first title-similarity (ingest already did
   URL-hash dedupe); each verdict persisted (`prefilter_verdicts`, kept/skipped
   + rule + score + reasons); only kept, fresh, untriaged verdicts are served
   via `articles_for_triage()`; symbol bonus never bypasses min_score or
   negative penalties. Relevance includes country/global macro news as
   market-mood input.
3. **Triage** (cheap model, batched): classify/score the pre-filtered set;
   summaries batched N-per-call with URL-hash summary cache (unchanged
   content = zero re-summarization); results cached.
4. **Route per subscriber** (zero tokens): map triaged items to each
   subscriber's tracked symbols, holdings, and fixed channels.
5. **Synthesize** (strong model, pre-filtered + triaged input only):
   per-subscriber company analysis, portfolio-informed observations, hold/sell
   notes with rationale + downside (investor-reviewed templates/rules).
6. **Briefing**: template assembly from live data + synthesis output; routed
   to fixed channels (`#stocks`, `#etfs`, `#bonds`, `#purchased`, `#investors`,
   `#daily`) in subscriber language; `#daily` carries the market overview +
   macro mood briefing (#35 composer) alongside the future gains/losses
   summary [settled 2026-12-31]; empty day degrades with a stated reason
   (never silent). Every model call logs a cost row in `llm_calls` (global
   cost rows until Phase 6.1 adds subscriber tagging).
7. **Web**: public endpoints derive from public-portfolio data only.

Config path: subscribers configure via Discord slash commands/modals →
triage gate → config agent prints proposed diff → author-only approval
button (15 min expiry) → apply + audit row. Fixed channel set/routing is not
subscriber-configurable.

## 4. DB sketch (ADR 0001; full DDL in migrations)

```
schema_version(version PK, applied_at, checksum)
subscribers(id PK, discord_user_id UNIQUE, display_name, role owner|subscriber,
            language, active, created_at, updated_at)
subscriber_profiles(subscriber_id PK/FK, preferences_json, updated_at)
sources(id PK, kind, name, url, state, owner_approved, config_json)
               -- state: approved | default-checked; approved fetched on opt-in
subscriber_sources(subscriber_id, source_id, PK pair)   -- opt-in links
articles(url_hash PK, source_id FK, title, url, published_at,
         collected_at, content_hash, triage_json, analysis_json)
symbols(id PK, ticker, exchange, name, active)         -- dynamic registry
subscriber_tracked_symbols(subscriber_id, symbol_id, PK pair)
subscriber_purchases(id PK, subscriber_id FK, symbol, asset_type, qty, price,
          currency, purchased_at, wrapper, source, created_at, updated_at)
          -- wrapper: IKE|IKZE|OKI|regular
subscriber_channel_routes(subscriber_id, channel_key, discord_channel_id,
          category_id, created_at, updated_at, PK(subscriber_id, channel_key))
          -- bot-provisioned fixed private channel set per subscriber (6.3)
portfolios(id PK, source, external_id, name, tier,      -- tier: long/savings
           base_currency, last_synced_at, subscriber_id NULL)
holdings(id PK, portfolio_id FK, ticker, units, avg_cost,
         currency, as_of, raw_json)
prices(id PK, ticker, exchange, date, close, currency,
       source)                                          -- GPW + embedded
fx_rates(id PK, date, base, quote, rate, source)        -- USD/PLN, EUR/PLN
briefings(id PK, date, subscriber_id, channel, payload_json, status,
          reason_if_empty, delivery_attempts, delivered_at, delivery_error)
          -- current migration owner-scoped UNIQUE(date,channel);
          -- status composed|empty|sent|failed; subscriber scoping in Phase 6.3
llm_calls(id PK, task, model, tokens_in, tokens_out, cost_est,
          created_at)  -- subscriber_id tagging added in Phase 6.1
synthesis_outputs(id PK, kind market|company, subject, prompt_version,
          input_hash, model, output_json, created_at, expires_at)
          -- UNIQUE(kind, subject, prompt_version, input_hash)
content_summaries(url_hash PK/FK, content_hash, summary, model,
          prompt_version, created_at, updated_at) -- URL-hash summary cache
suggestions(id PK, subscriber_id, rule_id, subject_key, kind, payload_json,
          first_seen_at, last_emitted_at, status active|resolved)
          -- deterministic screening notes + anti-spam state (3.6)
bond_notes(id PK, as_of, content_hash, payload_json, created_at)
          -- monthly treasury-bond screening snapshots + provenance (3.7)
job_runs(id PK, job, started_at, finished_at, status, counts_json, error)
secrets(name PK, subscriber_id NULL, ciphertext, hint, updated_at)
               -- per-subscriber myfund credentials only (ADR 0008)
audit_log(id PK, subscriber_id, action, payload_json, created_at)
settings(key PK, value_json, updated_at)                -- owner/server-managed
```

All timestamps ISO-8601 TEXT (UTC), explicit INTEGER PKs, no SQLite-only
types — Postgres migration stays mechanical (ADR 0001). Multi-tenant keys
(`subscriber_id`) exist from day 1 (Phase 6.1).

## 5. Config keys & precedence

Operator config is env/config file only (ADR 0008). No admin panel.
Boot validation fails fast with ONE error listing every missing required key.
Per-subscriber myfund credentials live encrypted in the secrets store, never
global config.

| Key | Where | Purpose |
|---|---|---|
| `APP_ENV` | env | local / prod |
| `SECRET_MASTER_KEY` | env | unlocks encrypted secrets store (per-subscriber creds) |
| `APP_DB_PATH` | env, default `data/marketmind.db` | DB location |
| `MYFUND_API_KEY` | env (owner) | owner myfund REST v1 auth (2.3) |
| `DISCORD_BOT_TOKEN` | env | bot REST delivery + channel provisioning (6.3) |
| `DISCORD_PUBLIC_KEY` | env | interactions signature verification (6.2) |
| `DISCORD_APPLICATION_ID` | env (optional) | slash-command registration helper |
| `DISCORD_OWNER_ROLE_ID` / `DISCORD_GUILD_ID` | env | owner role / server binding |
| `DISCORD_DAILY_BRIEFING_WEBHOOK` | env (optional legacy) | owner/legacy fallback only; not needed with bot mode |
| `DISCORD_CHANNEL_ROUTES` | env (optional legacy JSON) | manual route override; primary routes live in `subscriber_channel_routes` after provisioning |
| `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_API_KEY` | env | OpenRouter first (Q12) |
| `LLM_MODEL_TRIAGE`, `LLM_MODEL_SUMMARY`, `LLM_MODEL_SYNTH`, `LLM_MODEL_CONFIG` | env | per-task models (Q13; summary falls back to triage model if unset) |
| `LLM_PRICE_INPUT_PER_MTOK` / `LLM_PRICE_OUTPUT_PER_MTOK` | env (optional) | USD price fallback for `llm_calls.cost_est` when provider usage has no cost |
| `APP_*` | env | the rest; secrets never have defaults |

## 6. Secrets flow (ADR 0008)

```
global operator secrets: server env/config file only (gitignored, deploy-untouched)
  rotate: edit env file + DirectAdmin restart
per-subscriber myfund credentials:
  write:  /myfund link modal → verify via getPortfele.php
          → secrets.encrypt(value, master key) → secrets row (subscriber_id,
            ciphertext, hint)
          → response: {ok, masked_hint} only — value never echoed/logged
  read:   internals → secrets.get(subscriber_id, name) → decrypt
  delete: /myfund unlink → row deleted
```

Masked hint = last 4 chars only. No channel text accepts secrets; only the
dedicated myfund modal path. `/health` keeps the wrong-key secrets self-test.

## 7. Scheduler job registry (2.5)

| Job | Trigger | Notes |
|---|---|---|
| `gpw_xls_daily` | cron 18:15 Europe/Warsaw Mon-Fri + 900s jitter | raw under `data/gpw/<date>/` + sha256 manifest cache; HTML no-data -> `no_data`; 3 retries |
| `rss_fetch` | interval 60 min + 300s jitter | default feeds + dynamic Yahoo per-ticker feeds from active mappings; HTML no-feed rejection; URL/title dedupe; content cache (blocked domains -> feed_only); 2 retries |
| `source_fetch` | interval per source (jittered) | approved on-demand sources (Phase 6.5 #62) share the RSS pipeline |
| `myfund_sync` | cron 18:30 Europe/Warsaw + 300s jitter | owner wallets via `MYFUND_API_KEY` env (per-subscriber linking is Phase 6.6); GET `getPortfel.php?portfel=<exact name>&format=json`; myfund caches 5 min server-side (client adds none; poll floor not enforced in 2.3); one `as_of` per portfolio sync (Warsaw today), replace snapshot; apiKey never logged; public → #46 |
| `nbp_fx_daily` | cron 13:00 Europe/Warsaw Mon-Fri + 600s jitter | NBP table A with date-targeted catch-up over last 5 weekdays (dated endpoint, 404 = no publication; delayed table picked up by later run; per-date commits/savepoints); raw mid tokens preserved; 32 rates `(effectiveDate, CODE, PLN)` upsert; 3 retries |
| `daily_summary` | cron (after close) | `#daily` gains/losses per linked subscriber (same channel also carries #35 market overview/macro briefing) |
| `bond_note` | cron 07:00 Europe/Warsaw + 300s jitter | fetches official bond offer pages (primary) + pinned community parameter cache (cross-check/fallback), NBP reference-rate XML and GUS CPI yoy CSV; computes 8-type three-state screening note (review_candidate/no_clear_case/insufficient_data), first-period spreads vs NBP ref/CPI, fee/margin gates, staleness/source-conflict gating; stores `bond_notes` snapshot; only when offer month matches current Warsaw month and at least one row evaluable |
| `briefing_delivery` | cron 19:10 Europe/Warsaw + 120s jitter | delivers pending/failed briefings (`failed` retried while attempts < 5) for today + sweeps earlier dates: bot REST using DB-provisioned owner routes (`subscriber_channel_routes`) with optional legacy env `DISCORD_CHANNEL_ROUTES` override; owner/legacy webhook fallback only; 1900 UTF-16-unit chunking, 429 retry_after (header/body), 5xx/network retry (base 5s); same-channel failure alert with webhook fallback; statuses sent/failed + attempts/delivered_at/error; job-level retries 0; no secrets in errors. Phase 6 caution: bot alert webhook fallback must be revisited for multi-tenant isolation |
| `briefing_daily` | cron 19:00 Europe/Warsaw + 300s jitter | composes per-channel `briefings` payloads (daily/stocks/etfs/bonds/purchased/investors) from fresh synthesis outputs + stale/missing source notes (human-readable, no internal keys/issue numbers); missing sections stated in pl/en user-facing text (never silent); idempotent per date/channel but never overwrites delivery-final rows (statuses: composed/empty from composer, sent/failed from #36); job status partial when all channels empty; subscriber-scoped rows deferred to Phase 6 #60/#63 |
| `content_cache` | interval 60 min + 240s jitter | URL-hash summary cache for kept articles; unchanged content = cache hit (zero calls); changed content re-summarized via budget gateway (task summary, cheap model); cumulative hit-rate in `settings.content_cache_stats` for `/status` |
| `synthesis` | interval 60 min + 300s jitter | strong model (`LLM_MODEL_SYNTH` via budget gateway only) over triaged articles + live prices/FX; market summary + watchlist company analyses; `synthesis_outputs` content-hash/TTL cache; strict JSON validation |
| `triage` | interval 60 min + 180s jitter | cheap model (`LLM_MODEL_TRIAGE`) via budget gateway only; kept/fresh/untriaged articles batched 10 per call; stores ratings in `triage_json`; marks `triaged_at`; `llm_calls` row per call with cost |
| `prefilter` | interval 60 min + 120s jitter | zero-token rules engine; pending articles (missing/old-version verdict) get one verdict row oldest-first with batch limit (`prefilter_verdicts`); config from `settings.prefilter_config` (merged/validated); kept-only `articles_for_triage()` filters version + freshness + `triaged_at` cursor |
| `stale_source_check` | cron 21:00 Europe/Warsaw + 300s jitter | computes per-source last date / collected-today / stale flags for gpw_xls, nbp, rss, myfund (calendar-day thresholds 4/5/2/3; stale when age > threshold i.e. N+1 days); logs to `job_runs` (`partial` when any stale); read by briefing composer (#35) for daily stale/missing source notes. `run_collection_cycle()` in `app/collectors/orchestration.py` is an operational replay helper (not scheduled); default list derives from `default_jobs()` |

Registry = declarative `default_jobs()` in `scheduler/jobs.py` (`JobSpec`:
cron/interval trigger + jitter + retry/backoff); each run inserts a
`job_runs` row as `running` at start and finalizes it as `ok` / `partial` /
`failed` with counts, error and duration. One collector's exception never
kills the run (2.5) and failed attempts roll back partial writes. Discord
interaction handling is request-driven, not a scheduler job; `/status`
formatting is wired in Phase 6.2 (#59).

## 8. API surface draft

- `GET /health` — DB ping + secrets self-test (decrypt probe). No auth.
- `POST /discord/interactions` — Discord HTTP interactions endpoint
  (Ed25519 signature verification, 3-second deferred ack, follow-up via
  interaction webhook). Commands/modals/buttons only; no Gateway socket.
- `/api/public/*` — sanitized showcase endpoints (Phase 4): sources in use,
  collected-data stats, public-portfolio briefings. Reads ONLY public-derived
  read models — no code path to holdings/suggestions/per-subscriber data
  (ADR 0003). Sanitization asserted by tests (4.3).
- No `/admin/*` routes, no admin login (ADR 0008).

## 9. Testing stance (minimal, high-signal)

Guards per AGENTS.md: app boot, `/health`, secrets round-trip + wrong-key
failure, migration cleanliness (fresh + upgrade, twice), collector failure
isolation, briefing-not-silent, sanitization of public endpoints, no
unfiltered input to a strong model (including config agent), Discord
interaction signature verification + author-only approval, source state
guard (approved vs default-checked), multi-tenant isolation of profiles and
per-subscriber data. Nothing else — a test earns its place by catching a real
failure mode or it gets deleted.
