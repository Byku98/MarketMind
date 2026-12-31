# MarketMind — Build Roadmap

The plan. Design tree holds the decisions; this file holds the sequence and
the detail. Each phase ends with explicit exit criteria — a phase is done
when all of them pass, not when the code exists.

## Tracking

- **GitHub is the task tracker**: one milestone per phase, one labeled issue
  per actionable item, and one project item per issue. Close an issue only
  when its exit condition passes. TODO.md is an index of issue numbers and
  statuses.
- **Sync rule**: any scope/plan change updates this file, the design tree,
  and TODO.md in the same commit, then updates the milestone, issue, and
  project item. Move the project item to In Progress when work starts and
  Done when it merges.
- Task tags: 💰 money logic — consult `investor` before building.
  🔍 source questions — dispatch `market-scout`.
- Status marks: `[x]` done · `[~]` in progress · `[ ]` open.

## Phase 0 — Workspace & research foundation

Status: **done** (2026-11-29) except marked items.

- [x] Design tree closed (all decisions settled, `docs/planning/design-tree.md`)
- [x] Agents: `marketmind` (primary), `market-scout`, `investor`
- [x] Skill: `market-source-research` checklist
- [x] `AGENTS.md` conventions + hard invariants
- [x] 🔍 Source shortlist: 8 myfund portfolios + RSS portal set
      (`docs/planning/sources-shortlist.md`)
- [x] Session-log memory working (SESSION_LOG.md, TODO.md)
- [ ] P2 Glossary (`docs/glossary.md`) — domain-modeling pass: instrument,
      wrapper (IKE/IKZE/OKI), source, collector, briefing, placement
- [ ] P2 First ADRs (see 1.2)
- [ ] P2 myfund account + REST API key (USER action — unblocks holdings
      verification and endpoint-shape research)

## Phase 1 — Foundation — ✅ DONE 2026-11-30

Pivot note (2026-12-23, ADR 0008): admin panel removed from the product. The
built admin auth surface (1.7) is retired from the product; the encrypted
secrets service (1.5) stays and is repurposed for per-subscriber myfund
credentials (Phase 6.6). Cleanup tracked in Phase 6.

Goal: a runnable FastAPI app with config, secrets, DB, and admin auth —
the spine everything else plugs into. All tasks 1.1–1.7 done; exit criteria
met (gates green, boot smoke `/health` 200, issues #3–#9 closed). Next:
Phase 2 collectors.

- [x] **1.1 `docs/tech/architecture.md`** — DONE 2026-11-30 (58a2147), written before code. Deliverables:
      module map (`app/config/`, `app/db/`, `app/secrets/`, `app/collectors/`,
      `app/ai/`, `app/briefing/`, `app/admin/`, `app/web/`), data-flow sketch
      (source → collector → SQLite → pipeline → briefing → Discord), DB ER
      sketch, config-key table (names, prefixes, precedence), secrets flow,
      scheduler job registry, API surface draft (admin + public + health).
- [x] **1.2 ADRs 0001–0006** — DONE 2026-11-30 (8a1489f). The four planned
      decisions (0001 SQLite WAL + Postgres-migratable; 0002 token economy;
      0003 Discord-first; 0004 secrets encryption) plus the two "candidates"
      drafted in the same pass, now settled: 0005 migrations = versioned SQL
      runner (no Alembic in MVP); 0006 async app under Passenger via
      embedded uvicorn (NetVisor precedent). One decision per ADR, rejected
      alternatives named.
- [x] **1.3 Repo skeleton** — DONE 2026-11-30 (3316ec0): `app/` package per
      1.1; pyproject.toml; ruff + pytest green (15 high-signal tests);
      `/health` (DB ping + secrets self-test). tsc placeholder deferred to
      Phase 4 scaffold — no frontend exists yet.
- [x] **1.4 Config layer** — DONE 2026-11-30 (3316ec0): pydantic-settings,
      explicit env aliases; runtime secret resolution env > secrets DB >
      default; fail-fast lists ALL missing keys in one error.
- [x] **1.5 Secrets layer** — DONE 2026-11-30 (3316ec0): Fernet table
      (ciphertext, hint, updated_at), master key from env only, write-only
      admin surface (name+hint), env override at read time, persisted
      self-test probe → wrong key degrades `/health`.
- [x] **1.6 DB schema + migrations** — DONE 2026-11-30 (3316ec0): 12 tables
      + indexes, Postgres-migratable types (money as TEXT), WAL/foreign_keys/
      busy_timeout per connection (thread-local), ADR 0005 runner with
      checksum gate.
- [x] **1.7 Admin auth** — DONE 2026-11-30 (3316ec0): single admin env
      password, itsdangerous signed cookie (12h TTL), /admin/* middleware,
      logout, in-process rate-limited login (5/5 min).

Exit criteria: app boots locally; `/health` green (DB + secrets self-test);
secrets round-trip passes (enter → masked → replace; value never returned);
migrations run clean twice (fresh + upgrade path); every gate green; missing
env keys produce one boot error listing all of them.
**MET 2026-11-30** (3316ec0): 15 tests green + ruff clean; boot smoke verified
`/health` → `200 ok`; all seven Phase 1 issues (#5–#9 + docs #3/#4) closed.

## Phase 2 — Collectors

Goal: real data landing in SQLite on a schedule. Depends on Phase 1.

- [x] **2.0 Symbol registry design** — dynamic tracked set: WIG20/WIG80
      constituents, GPW ETFs (incl. kalendarium-driven composition changes),
      US large caps; per-source symbol mapping (GPW ticker ≠ Yahoo symbol);
      per-subscriber tracked symbols configured via Discord slash commands
      (Phase 6.2/6.5) over an owner-curated catalog; feeds 🔍 per-ticker Yahoo
      URL generation. Design agreed + schema/loader landed 2026-12-30 (#10,
      #79; `docs/tech/symbol-registry.md`); seed expands from #11 output.
- [x] **2.1 GPW archive collector** — daily XLS downloads (akcje, indeksy,
      ETF, obligacje) after market close (~17:30 CET); parse (xlrd — legacy
      BIFF8 `.xls`, verified 2026-12-30; NOT openpyxl) → `prices`; raw XLS
      archived under `data/gpw/<date>/` with sha256 manifest for re-parse and
      skip-re-download; HTML no-data response (weekend/holiday/not-yet-
      published) recorded as `no_data`, not a failure; plain non-browser UA
      required (browser UAs get reset); scheduled `gpw_xls_daily` cron
      18:15 Europe/Warsaw Mon–Fri + 900s jitter. Implemented 2026-12-30 (#11);
      seed catalog `app/symbols/gpw_archive_seed.json` (571 GPW symbols).
- [x] **2.2 RSS pipeline** — fetchers per portal in `sources-shortlist.md`;
      encoding + CDN gotcha handling; dedupe: url_hash PK + title similarity
      within window; `published_at` vs `collected_at` stored separately;
      content fetch + text extraction (readability) with URL-hash cache;
      per-source parser isolation (one broken feed never blocks others).
      Implemented 2026-12-30 (#12): verified URLs + browser UA for
      CNBC/Yahoo; feedparser on raw bytes + HTML rejection; normalized URL
      hash (strip utm/tsrc/feed_item_type) and composite hash for GPW
      calendar; accent-insensitive title similarity 48h window; freshness
      filter 14d; migration 0003 (`summary`, `content`, `content_status`,
      `fetched_at`); blocked-domain feed-only fallback; `rss_fetch` hourly
      + 300s jitter; dynamic Yahoo per-ticker feeds from active mappings.
- [x] **2.3 💰 myfund REST client** — ✅ VERIFIED LIVE 2026-11-30 (scout
      report + developer probe). REST v1: paths end `.php`, auth = `apiKey`
      URL query param (NOT header; redact from logs). Flow:
      `getPortfele.php` discovery (6 own wallets confirmed) →
      `getPortfel.php?portfel=<exact name>&format=json` full scope daily
      snapshot (JSON response; `tickers` keyed dict; prices embedded) /
      `scope=portfel` for cheap triage (summary only, no top-level status);
      myfund server caches 5 min (client adds no cache; poll floor not
      enforced in 2.3); HTTP 200 even on logical errors —
      branch on `status.code`; numbers arrive as hostile strings
      (+-prefixed, `&nbsp;`). Own wallets only — public portfolios NOT
      reachable (only path: user subscribes in-app, untested → #46/#64).
      Auth from config (`MYFUND_API_KEY` owner env). Official MCP also
      verified live (OAuth DCR+PKCE, 14 tools incl. positions/dashboard/
      prices/disclosures, 60 reads/min documented, tokens in local `.env`):
      richer than REST — candidate for the money-logic tier (Phase 3/4);
      REST stays the collector tier. Holdings model reviewed by `investor`
      before it feeds suggestions (Phase 3 gate).
      Implemented 2026-12-30 (#13): `MyFundClient`, key redaction, hostile
      number normalization, `sync_myfund` portfolios/holdings snapshots
      (fetch-first then one transaction + per-wallet savepoints; one Warsaw-
      today `as_of` per portfolio sync, replace snapshot = idempotent),
      `myfund_sync` cron 18:30 Europe/Warsaw + 300s jitter, 3 retries.
      Live probe: 6 wallets / 13 holdings / 0 errors.
- [x] **2.4 NBP collector** — daily FX table (A), reference rates; into
      `fx_rates` (USD/PLN and EUR/PLN matter for US holdings P/L).
      Implemented 2026-12-31 (#14): `https://api.nbp.pl/api/exchangerates/
      tables/A/?format=json`; raw `mid` tokens preserved via
      `json.loads(parse_float=str)`; 32 rows `(effectiveDate, CODE, PLN,
      mid, nbp)` upserted idempotently; date endpoint 404 = no publication
      (partial/no_data, not failure); `nbp_fx_daily` cron 13:00 Europe/
      Warsaw Mon–Fri + 600s jitter, 3 retries. Live probe: effective
      2026-12-30, USD 4.1821 / EUR 4.4368, 32 rows.
- [x] **2.5 Scheduler + run log** — APScheduler in-process; job registry with
      per-source jitter; retry + exponential backoff; failure isolation
      (one collector's exception never kills the run); `job_runs` row per
      execution (status, counts, duration, error); owner inspection via
      Discord `/status` (helper ready: `recent_job_runs`; command wiring is
      Phase 6.2 #59). Implemented 2026-12-30 (#15).
- [x] **2.6 Collection orchestration** — daily full run sequence + per-source
      independent schedules; "collected today" flag per source; stale-source
      detection (no data in N days → flag in run log + briefing note).
      Implemented 2026-12-31 (#16): `app/collectors/orchestration.py`
      (`collection_status`, `stale_source_check_job`, operational
      `run_collection_cycle` helper derived from `default_jobs()`, not
      scheduled); scheduled `stale_source_check` daily 21:00 Europe/Warsaw
      + 300s jitter (status `partial` when any source stale; calendar-day
      thresholds gpw 4 / nbp 5 / rss 2 / myfund 3, stale when age exceeds
      threshold i.e. N+1 days, overridable); collected-today is false on
      weekends/holidays, RSS freshness = last new article insert; briefing
      note read by briefing composer (#35); GPW daily job catches up last 5 weekdays
      missing from `prices` (per-date commits/savepoints, inner status/no_data
      recorded); NBP daily job catches up last 5 weekdays via dated endpoint
      so late publication is picked up by the next run (404 = no_data normal).

Exit criteria: one full run populates prices (GPW + NBP), articles (every
portal), portfolio snapshots (once key exists) — each independently of the
others; killing one source mid-run leaves the rest complete; `job_runs`
shows the whole story; re-running the same day does not duplicate rows.

## Phase 3 — AI intelligence

Goal: the product. Token-tiered analysis → daily briefing in Discord.
Depends on Phase 2 data flowing. 💰 investor reviews before first generation.

- [x] **3.1 Pre-filter rules engine** — config-driven rules (recency,
      dedupe, source weight + keyword/macro weights + negative noise,
      symbol relevance) that shrink the raw set BEFORE any model call;
      every article gets a rule-verdict row (kept/skipped + which rule) —
      auditability of the token economy. Implemented 2026-12-31 (#28):
      `app/ai/prefilter.py` + migration `0004_prefilter_verdicts.sql`
      (`prefilter_verdicts` one row per article with `triaged_at` cursor;
      config via `settings.prefilter_config` JSON merged over defaults and
      validated, version `prefilter-v1`); rules: recency, oldest-first
      title dedupe (content_hash mutable → not used), source weights,
      whole-word/diacritic-insensitive keyword + negative weights, active
      **stock** symbol matching via case-sensitive token/bigram (no
      substring false positives; symbol bonus subject to min_score/negative
      penalties). Pending selection covers missing/old-version verdicts
      oldest-first with batch limit (no backlog starvation);
      `articles_for_triage()` is the only kept/fresh/untriaged read model;
      zero LLM imports/calls; `prefilter` job interval 60 min + 120s jitter.
- [x] **3.2 Triage tier** — cheap model (per-task model from settings) rates
      filtered articles: relevance/sentiment/actionability; batched N per
      call; per-call cost logged (`job_runs` or `llm_calls` table).
      Implemented 2026-12-31 (#29): `app/ai/budget.py` is the ONLY LLM
      gateway (OpenAI-compatible `/chat/completions` via httpx; logs every
      call to `llm_calls` with tokens/cost, commits cost row immediately,
      redacts key from errors); `app/ai/triage.py` consumes only
      `prefilter.articles_for_triage()` kept/fresh/untriaged articles,
      batches `LLM_MODEL_TRIAGE` (batch 10, content cap 1500 chars), strict
      JSON validation (relevance 0-1, sentiment -1..1, actionability 0-1,
      exact url_hash set), stores `articles.triage_json` with
      `triage-v1` prompt version, marks `triaged_at`, commits per batch;
      invalid output raises for runner retry while cost stays logged.
      Config adds optional `LLM_PRICE_INPUT_PER_MTOK`/
      `LLM_PRICE_OUTPUT_PER_MTOK` fallback cost estimate. Scheduled `triage`
      interval 60 min + 180s jitter (default jobs 8 with synthesis).
- [x] **3.3 Synthesis tier** — strong model for company analysis (tracked-
      symbol/holdings-driven) and market summary; prompt templates versioned
      in repo; outputs cached by content hash with TTL.
      Implemented 2026-12-31 (#30): `app/ai/synthesis.py` + migration
      `0005_synthesis_outputs.sql` (`kind` market/company, `subject`,
      `prompt_version` synthesis-v1, `input_hash`, `model`, `output_json`
      `{text,key_points,risks}`, `created_at`, `expires_at`; unique cache
      key + TTL 6h default). Strong model (`LLM_MODEL_SYNTH` via budget
      gateway, task=synthesis) sees ONLY triaged articles (`triage_json IS
      NOT NULL`, top 20 by relevance) + live Phase 2 data (latest GPW
      indices closes, NBP USD/EUR rates, company price history); strict JSON
      output validation; watchlist resolution explicit → settings
      `synthesis_watchlist` → holdings stock tickers fallback (max 10);
      skipped when no data/work; cache hit avoids calls; invalid output
      raises without caching while cost stays logged; `get_latest_synthesis`
      helper for briefing composer; `synthesis` job interval 60 min + 300s
      jitter. Review FAIL fixes: market indices restricted to headline set
      (WIG20/WIG30/WIG/MWIG40/SWIG80/WIG140) at latest `gpw_xls` date (no
      bond indices, no cross-source date mismatch); holdings fallback maps
      real myfund tickers (myfund mappings / compact exact / unique stock
      prefix like PKO→PKOBP); synthesis pool joins prefilter
      `decision='kept'` current version + freshness (stale/rule-rejected
      never reaches strong model); company matching scans full triaged pool
      (not starved by global top-20); skipped/failed subjects recorded in
      counts; per-subject failure isolation (`partial`, no whole-run abort);
      expired cache pruning + `get_latest_synthesis` fresh-only by default;
      buy/sell-language suppression beyond prompt is deferred to investor
      gate #33 / Discord #36.
- [x] **3.4 Content cache** — URL-hash keyed summary cache (skips re-summing
      unchanged content); hit-rate visible via owner `/status`.
      Implemented 2026-12-31 (#31): migration `0006_content_summaries.sql`
      (`content_summaries`: url_hash PK, content_hash, summary, model,
      prompt_version summary-v1, created_at/updated_at);
      `app/ai/content_cache.py` summarizes only kept current-version articles
      (cheap model via budget gateway, task `summary`, batches of 10) and
      skips unchanged content with zero model calls; hits require matching
      content_hash + prompt_version; changed content re-summarized and
      upserted; all kept articles scanned (no fixed top-N window); cumulative
      hit/miss/run stats persisted in `settings.content_cache_stats`;
      `content_cache_stats()` helper for owner `/status` (#59 wiring);
      per-batch failure isolation (partial, failed-batch spend counted);
      `content_cache` job interval 60 min + 240s jitter (default jobs 9);
      summary model from optional `LLM_MODEL_SUMMARY` fallback to triage.
- [x] **3.5 💰 P/L engine** — cost basis from myfund holdings (multiple
      wallets aggregated) or the manual purchase ledger until a wallet is
      linked × current prices (GPW close + NBP FX for USD/EUR positions);
      realized vs unrealized; per-tier (long-term vs savings) aggregation.
      Model reviewed by `investor` before wiring. Implemented 2026-12-31
      (#32): investor review verdict **CHANGES REQUIRED → implemented**
      (snapshot unrealized P/L only; realized explicitly `null` /
      `no_transaction_ledger`, deferred to Phase 6.6/#63; current-FX P/L
      labelled as translation excluding FX on invested cost; tier
      owner-assigned only with `unassigned` bucket). `app/portfolio/pl.py`
      exact Decimal engine: cost from `wartoscZakupu` or units ×
      `cenaZakupu` with conflict detection/alternatives, GPW same-day close →
      myfund snapshot (bonds/foreign/unknown; bonds labelled valuation
      change) → prior close within 4 days flagged, NBP FX on/before price
      date within 4 days (never 1.0 fallback), missing/stale/ambiguous data
      explicit `null` + issue codes + value/P&L coverage counts, duplicate
      tickers kept per wallet and aggregated by tier `(ticker, currency)`,
      `symbol_mappings` myfund resolution. `app/portfolio/format.py` PL/EN
      wording guardrails wired into composer `#purchased` (detail) and
      `#daily` P/L summary; no action/tax advice language. Verified live
      myfund snapshot semantics (16 holdings: cost/valuation identities
      consistent, 3 currencies, 4 bonds). Tests: `tests/test_pl.py` (18
      cases covering investor mandatory test list + review-note fixes:
      reconciled P/L-covered subtotal, invalid snapshot date/stale snapshot
      issues, GPW/myfund conflict propagation, currency conflicts, **156
      total passed**). Review note fixes: tier P/L line displays reconciled
      P/L-covered market value (`pnl_covered_market_value_pln`), detail shows
      known values when P/L withheld, price-date FX wording, snapshot
      staleness flag, explicit invalid `as_of`, no broad bond prefix guessing,
      no "— PLN" leak for unsupported-base positions. **Remaining:** realized
      P/L, true base-currency total return, daily gains/losses change and
      manual ledger land with #63/6.6; daily change not inferred from
      unverified `zysk` fields.
- [x] **3.6 💰 Suggestion engine** — buy/sell candidates + placement logic
      (wrapper limits IKE/IKZE/OKI, horizon, illiquidity) from holdings +
      market state; every template and rule passes `investor` review BEFORE
      first generation run (and runtime analysis prompts run only on
      prefiltered input); suggestions carry rationale + downside statement.
      Implemented 2026-12-31 (#33): investor review verdict **PASS on scope /
      CHANGES REQUIRED guardrails → implemented** (deterministic
      review-candidate-only; no LLM anywhere in decision path; tier/wrapper
      never inferred from wallet names; contribution-limit room never
      computed — static caps with verify caveat; percentage P/L alone never a
      trigger). `app/portfolio/suggestions.py` pure engine:
      `generate_suggestions` deterministic IDs/bilingual title+rationale+
      downside, explicit not_suggested evaluation rows reconciling
      evaluated=candidates+none, caps 5 total / 3 watchlist with suppressed
      count, priority order blockers→tier precondition→warnings→placement→
      watchlist; `evaluate_placement` conditional wrapper notes (regular
      taxable default when omitted, IKE/IKZE candidates only with long tier
      and >=60m horizon, static 2026 caps 28,260/11,304/16,956 PLN, OKI never
      proposed and "launches 2027-01-01" note, bond tenor caveat). Gating:
      unassigned tier only precondition/assign-tier note; snapshot_stale
      wallet suppressed; stale/prior price price_stale; missing/stale FX;
      cost/currency/source conflicts data blockers; zero/negative units;
      bonds labelled valuation change; foreign FX caveat; coverage <80%
      suppresses concentration/currency as insufficient_coverage. Warning
      rules: concentration >=35% aggregated across wallets, non-PLN currency
      >=50%, tier-instrument mismatch, bond-savings liquidity note, coverage
      incomplete; watchlist candidates need fresh price/FX + <=3-day
      synthesis with key_points & risks, max 3, concentration-warning
      exclusion. Persistence migration 0008 `suggestions` with
      active/resolved anti-spam (content change or 7-day cooldown re-emit,
      one resolved note, same-day idempotent briefing payload). Composer
      wires #purchased (holding blockers/placement/tier/concentration) and
      #daily (watchlist + currency warnings) with disclaimer footer, counts
      (shown in section + overall evaluated/not-surfaced/suppressed), as-of
      dates; composer also generates placement notes for assigned
      tier/instrument classes held (wrapper omitted default, static caps,
      OKI note). Tests: `tests/test_suggestions.py` 23 cases covering
      investor mandatory list (tier-name anti-inference, no P/L-only
      triggers, negative/zero units, cost conflict + coverage suppression,
      stale wallet, price/FX gating, bond caveat, duplicate aggregation,
      watchlist freshness/no-LLM, determinism, persistence, caps, wording
      lint, placement, composer) + review-fix cases (currency threshold/
      aggregation/suppression, watchlist concentration exclusion under low
      coverage, day-2 active visibility + date-normalized anti-spam +
      cooldown branch, resolved notice same-day persistence + pruning,
      multi-tenant composite PK, PL/resolved formatting, IKE/IKZE gating,
      36-month horizon wording, no raw codes/duplicate headings);
      full suite **179 passed**; ruff clean. Review fixes: material signature
      normalizes dates (no daily false change; 7-day cooldown reachable),
      current active items stay visible in next-day composer while
      `emitted` tracks new/change/cooldown transitions, resolved notices kept
      same-day, per-section shown counts, single heading, placement notes
      wired into composer, IKE/IKZE only long tier + >=60m, watchlist
      exclusion independent of coverage suppression, cap-suppressed eval
      rows reason `suppressed_cap`, composite PK `(subscriber_id, id)`,
      resolved rows pruned per subject, translated coverage/suppressed
      wording, single OKI note, Polish placement labels. **Deferred
      (documented):** sizing/cash allocation,
      contribution-room tracking, OKI live, risk profile/horizon/suitability,
      realized/tax logic, bond maturity ladder, volatility/turnover filters,
      optional LLM rephrasing (all tied to #63/6.6/later risk-profile).
- [x] **3.7 💰 Bond suggestion (LOW priority — last)** — community datasets
      (pinned) + NBP rates → buy/no-buy note. Extend if macro layer arrives.
      Implemented 2026-12-31 (#34): investor review verdict **PASS on scope /
      CHANGES REQUIRED framing → implemented** — no literal buy/no-buy; approved
      three-state screening note (`review_candidate` / `no_clear_case` /
      `insufficient_data`), no ranking, no LLM. `app/bonds/note.py` +
      `app/collectors/bonds.py` + migration 0009 `bond_notes`; `bond_note`
      cron 07:00 Europe/Warsaw + 300s jitter (default jobs 12; collection
      cycle excludes it). Sources: official offer pages primary
      (obligacjeskarbowe.pl 8 types), pinned community parameter cache
      (commit 78b972c) cross-check/fallback for fee/margin with conflicts ->
      `insufficient_data`; NBP ref XML; GUS CPI yoy CSV (stale >2 months ->
      inflation rows insufficient); offer month derived from sale windows must
      match current Warsaw month else note suppressed (stale never re-emitted).
      Rules: exact Decimal spreads vs NBP ref and CPI yoy; margin shown as
      component never folded/numeric; MIN_SPREAD_PP=0.25, MIN_MARGIN_PP=0.50,
      LOCKED_FEE_PLN=50.00 (exception maturity <=6m); sale window closed ->
      no_clear_case; missing field/conflict/benchmark -> insufficient_data;
      all insufficient -> whole note suppressed; category-specific downside;
      mandatory disclaimer no yield/forecast/tax advice. Composer un-degrades
      `#bonds` with current-month note (stale/missing shows degraded reason;
      no duplicate in #daily). Tests `tests/test_bonds.py` 15 cases (all 8
      types/states/spreads/no ranking, negative real spread, locked fee +
      6m exception, stale offer, missing/stale CPI, missing NBP ref, partial
      block/conflict/sale-window/all-insufficient, wording lint, determinism/
      idempotency/store, parsers + dual-source merge + fallback + conflict,
      job store/idempotence, job registration, composer current/stale);
      review fixes added: official fee parsing (current regime / no-fee),
      OTS official-vs-community fee conflict, exact 50.00 fee and 6-month
      month-end boundary, rollover tie preferring current month, NBP Accept
      `*/*` header contract, benchmark-only spreads on non-insufficient rows,
      single `#bonds` heading; **198 passed**; ruff clean.
      Live re-smoke 2026-12-31 with shipped headers: all 8 official pages +
      pinned cache + NBP 3.75 + CPI 3.1 parsed with no source errors; 4
      inflation review candidates, TOS `no_clear_case` sale window closed
      (official ended 30.12), ROR/DOR `no_clear_case` margin below, OTS
      `insufficient_data` `source_conflict` (official page says free early
      redemption vs pinned feed 99.99) — honest conflict, never picked.
      **Deferred:** computed/real yields,
      secondary prices, after-tax, wrapper/allocation, tenor ladder,
      historical series, macro forecasting (needs separate investor gate).
- [x] **3.8 Briefing composer** — sections: market overview, macro/country
      mood, watchlist companies, portfolio (P/L + suggestions), bonds note;
      per-channel formatting for daily-briefing; graceful empty-data days
      (briefing says what's missing, never silent). Implemented 2026-12-31
      (#35): `app/briefing/composer.py` composes per-channel `briefings` rows
      (daily/stocks/etfs/bonds/purchased/investors) from fresh market +
      company/ETF synthesis outputs (synthesis now accepts stock and ETF
      watchlist symbols), stale-source notes in human-readable pl/en text
      (no issue numbers/phase jargon/raw keys), user-facing degraded reasons
      for bonds/portfolio/investors; empty channels get non-empty payload
      text + `empty` + `reason_if_empty`; composed rows status `composed`,
      delivery #36 sets sent/failed, composer never overwrites sent/failed;
      idempotent per (date, channel); `briefing_daily` job cron 19:00
      Europe/Warsaw + 300s jitter, status partial when all channels empty
      (default jobs 11 with delivery). **Scope note:** composer is
      owner-scoped until Phase 6.3 #60/#63 adds subscriber_id + per-subscriber
      routing/language to `briefings` (unique date+channel now); follow-up
      comment on #60. Settled 2026-12-31 (user): #daily carries market
      overview + macro mood (#35 composer) AND the daily gains/losses summary
      once P/L lands (design-tree/architecture updated).
- [ ] **3.9 Discord delivery** — bot REST client (token from server env) to
      per-subscriber channels; webhook fallback only for owner/legacy single
      channel; rate limits, retry; delivery failures alert to the same channel.
      Code implemented 2026-12-31 (#36): `app/discord/delivery.py` +
      migration 0007 delivery columns (`delivery_attempts`, `delivered_at`,
      `delivery_error`); bot mode (`DISCORD_BOT_TOKEN` +
      `DISCORD_CHANNEL_ROUTES` JSON → `/channels/{id}/messages`),
      owner/legacy single-channel webhook fallback
      (`DISCORD_DAILY_BRIEFING_WEBHOOK`); 1900 UTF-16-unit chunking, 429
      retry_after (header or body), 5xx/network exponential backoff
      (base 5s), same-channel failure alert with webhook fallback, statuses
      composed/empty → sent/failed, failed rows retried while
      `delivery_attempts < 5`, scheduler sweep delivers earlier pending/late
      rows, secrets never in errors/rows; `briefing_delivery` cron 19:10
      Europe/Warsaw + 120s jitter (default jobs 11; job-level retries 0 —
      retry handled in-row). **Exit still open:** real end-to-end Discord
      smoke needs Discord bot token/routes or owner webhook in server env and
      a Phase 3 release; token cost per briefing per subscriber lands with
      Phase 6.3/#63.

Exit criteria: end-to-end daily run produces a real briefing in real Discord
channels from live data; token cost per briefing measured and stored per
subscriber; zero model calls happen on unfiltered raw sets (assert in tests);
every suggestion template has an investor-review pass recorded; empty day
degrades with a stated reason; channel delivery follows fixed routing.

## Phase 4 — Web surfaces

Goal: public sanitized showcase only (pivot 2026-12-23: admin UI removed by
ADR 0008; config happens in Discord, Phase 6). Depends on Phase 1–3.

- [ ] **4.1 Public landing** — sanitized data endpoints + static frontend
      (Vite+React): sources in use, capability highlights, collected-data stats
      (counts, categories, freshness), briefings derived from tracked PUBLIC
      portfolios only. Sanitization is enforced by endpoint design (public API
      physically cannot serve strategy data). No login, no config surface, no
      per-subscriber data.
- [x] ~~4.2 Admin UI~~ — REMOVED 2026-12-23 (ADR 0008): no admin panel, no
      admin login; operator config is server env/config file only.
- [ ] **4.3 Sanitization tests** — automated check: every public endpoint
      response asserted free of holdings, suggestions, P/L, per-subscriber
      data, and internal config.
- [ ] **4.4 tsc gate live** — frontend typecheck joins CI gates.
- [ ] **4.5 Secret rotation and env hygiene** (re-scoped 2026-12-23, ADR
      0008) — rotate secrets exposed in chat on 2026-11-30 (myfund key,
      Discord webhook/bot token, MCP tokens); confirm server env/config file
      is the only home for system secrets (never repo, logs, or Discord
      channel text); `/health` self-test intact; redaction checked.
      Per-subscriber myfund credentials belong to Phase 6.6.

Exit criteria: public API provably serves zero strategy specifics or
per-subscriber data (4.3 green); showcase includes collected-data stats and is
mobile-readable; zero admin surface shipped.

## Phase 5 — Ops

Goal: deployed on SEOHost, updated by tag, observable. Depends on Phase 1–4.

- [x] **5.1 Passenger packaging** — `passenger_wsgi.py` app entry, server-side
      `.env` (never in repo), Python 3.13 venv, LiteSpeed static asset
      config; local WSGI-shim smoke (`tests/test_passenger_wsgi.py`) to catch
      env drift. Scaffold + tag-driven FTP workflow landed 2026-12-23; live
      on SEOHost 2026-12-30 (`v0.1.0`, `/health` green; #41 closed,
      `docs/tech/deploy.md`); `v0.2.0` with Phase 2 collectors deployed
      2026-12-31 (`/health` green).
- [ ] **5.2 CI/CD** (Q21 — detail deferred "as we go") — gates (ruff, pytest,
      tsc) → build → release artifact → FTP(S) upload-only deploy (never
      touch `data/`, `.env`, `logs/`) → smoke `/health`; credentials as
      masked+protected CI variables; tag = release button. Port from
      `../NetVisor` pipeline.

**Branching & release rules** (codified 2026-11-29):

- Trunk-based: `main` is the only long-lived branch; no `develop`, no
  environment branches.
- `main` protected — no force-push or deletion. Every change starts on a
  short-lived `fix/`, `feat/`, `ux/`, `refactor/`, `docs/`, or `chore/` branch,
  one logical change per branch. Push it to origin at creation. Squash-merge
  with a descriptive message and delete the local branch afterward. Keep
  the remote branch while review is in flight.
- Release = semver tag `vX.Y.Z` pushed on `main`. Branch heads never deploy.
  Hotfix = `fix/` branch, squash-merge, then patch tag. Release artifacts
  kept for rollback (redeploy previous artifact). Before a tag or any push
  that touches production/demo hosting, warn the user and await approval.
- Secrets never enter git on any branch: `.env` exists only on the server;
  runtime secrets live in the encrypted DB / env vars.
- [ ] **5.3 Rollback drill** — redeploy previous release artifact once,
      deliberately, documented.
- [ ] **5.4 Monitoring** — collection-failure alert, briefing-silence alert
      (no briefing by T+2h → alert), token-spend anomaly check → Discord;
      weekly digest optional.
- [x] **5.5 TLS + subdomain** — marketmind.tomaszbyczek.pl + certificate via
      DirectAdmin (USER side; done 2026-12-30, #48 closed).

Exit criteria: tag → deployed → smoke-green, executed twice end-to-end;
rollback drill done once; a simulated collector failure produces a Discord
alert within its run.

## Phase 6 — Discord multi-tenant interface

Goal: invite-only subscribers configure and receive their own feeds entirely
through Discord, with no admin panel. Decisions: ADR 0007 (interaction,
channels, agents, source states), ADR 0008 (env-only operator config).
Depends on Phase 1–3; starts alongside Phase 2 collectors. Prerequisites:
#48 public HTTPS for Discord interactions endpoint; #46 public portfolio
data for `#investors`; myfund OAuth callback verification debt.

- [x] **6.1 Multi-tenant data model + invite-only onboarding** — subscriber/
      agent profile schema from day 1 (tracked symbols, ledger, source
      preferences, language, per-subscriber LLM/job logs, audit rows); owner
      = subscriber #1 with owner role; owner invites member → role → bot
      provisions private category. No self-serve signup, no billing.
      Implemented 2026-12-31 (#58): migration 0010 subscribers/
      subscriber_profiles/subscriber_tracked_symbols/subscriber_purchases/
      subscriber_sources/subscriber_channel_routes/audit_log + llm_calls/
      job_runs subscriber_id; single-owner partial unique index +
      OwnerConflictError; `ensure_subscriber` upserts on first authorized
      guild interaction; invite-only via Discord server membership + owner
      role env; tests test_multitenant_discord.py.
- [x] **6.2 Discord interaction endpoint + slash-command surface** — FastAPI
      HTTP interactions endpoint (signature verification, 3s ack + deferred
      follow-up), no Gateway websocket, no message-content intent. Commands
      (English): `/track add|remove`, `/purchase add|edit|remove`,
      `/source request`, `/source list`, `/investor request`,
      `/myfund link|unlink`, `/settings language`, `/config show`, `/status`.
      Audit row per mutation. Public HTTPS prerequisite: #48.
      Implemented 2026-12-31 (#59): `app/discord/interactions.py`
      Ed25519 timestamp+raw-body verification, PING, deferred type 5 +
      background PATCH follow-up, all command families routed with option
      validation, guild binding + owner-role check, audit rows per mutation,
      `/settings language` persistence, `/config show`/`/status`/`/source
      list`; `/source request` + `/investor request` recorded in audit for
      owner review; `/myfund link` refuses channel secrets and defers to
      Phase 6.6 modal/key flow; `register_commands` helper for
      `DISCORD_APPLICATION_ID` + bot token. Tests cover signature, 401,
      deferred ack/follow-up, command routing, audit rows, guild binding and
      command registration.
- [ ] **6.3 Per-subscriber channel provisioning + language preference** —
      private category with fixed bot-provisioned channels: `#assistant`,
      `#purchased`, `#stocks`, `#etfs`, `#bonds`, `#crypto` (placeholder),
      `#investors`, `#daily`; server-global `#howto` and `#requests`.
      Fixed routing, users cannot create/delete/rename. Feed/reply language
      PL/EN per subscriber; commands stay English. **Core implemented
      2026-12-31 (#60, issue stays open for remaining feed fan-out):**
      `app/discord/provisioning.py` creates one private category per
      subscriber + exact fixed 8-channel set via Discord REST with privacy
      overwrites (@everyone denied view; subscriber view/read only, no
      manage/send; bot send/manage), idempotent/resumable, routes persisted in
      `subscriber_channel_routes`; delivery uses DB-provisioned owner routes
      when env routes absent (webhook stays optional legacy); composer
      resolves owner language preference; `/settings language` updates it.
      **Remaining for #60 exit:** subscriber-scoped briefing fan-out for
      multiple subscribers (currently composer/briefings remain owner-scoped
      until #63/6.6 myfund wallet data lands); once that lands, language
      preference will drive each subscriber's feeds.
- [ ] **6.4 Config agent loop** — cheap triage gate first (off-topic
      instructions and secrets refused; only triaged input reaches the strong
      config agent); agent prints proposed config diff; author-only approval
      buttons (~15 min expiry, newer proposal replaces old); apply + audit
      row. Channel set/routing not user-configurable.
- [ ] **6.5 Source catalog** — approved (opt-in; fetched only while ≥1
      subscriber opts in) vs default-checked (fetched every cycle); shared
      global fetch/cache by URL hash; per-subscriber filtered views;
      `/source request` → `#requests` thread, public discussion, owner-only
      approve/deny, owner promotes approved → default-checked. Relevance
      includes country/global macro news as market-mood input.
- [ ] **6.6 Purchased ledger, `#daily` summary, myfund wallet linking** —
      manual `/purchase add|edit|remove` modal (symbol, asset type, qty,
      price, date, currency, wrapper IKE/IKZE/OKI; omitted = regular taxable
      purchase) while unlinked. Myfund linking: OAuth primary (public HTTPS
      callback verification); modal API-key fallback encrypted per subscriber
      (write-only, redacted, `/myfund unlink`); multiple wallets aggregated
      into `#purchased` and `#daily` (daily gains/losses). Once a private
      wallet is linked, manual `/purchase` remains available but is obsolete —
      data comes from myfund wallets. Owner key in server env.
- [ ] **6.7 `#investors` public portfolio tracking** — curated public
      portfolio catalog + `/investor request` flow via `#requests`; posts
      snapshot diffs of tracked wallets (new/exited/resized positions) between
      updates; gated on #46; graceful "no linked public portfolio data yet".
- [ ] **6.8 `#crypto` placeholder** — fixed channel posts only an "under
      construction" notice; no crypto collection or analysis (sourcing
      deferred #70).
- [ ] **6.9 Shared group/overview channels** — in current scope; design
      discussion happens later once core works; this issue tracks the design
      follow-up and spawns implementation issues.
- [ ] **6.10 Runtime agent model** — shared stateless pipeline + per-
      subscriber stored agent profiles; major agent = orchestrator; investor
      gate = build-time review of templates/rules + runtime analysis prompts
      over prefiltered per-subscriber context (rationale + downside);
      per-subscriber LLM logging; no per-user persistent agent processes.
- [ ] **Cleanup task** (part of 6.1/6.2) — remove dead Phase 1 admin auth/
      secrets-admin code and admin-owned settings per ADR 0008.

Exit criteria: invited subscriber gets private fixed channels and configures
feeds through slash commands + agent diff approval; shared catalog states +
shared fetch cache tested; myfund linking (OAuth or modal fallback) feeds
`#purchased` and `#daily`; `#investors` diff posts per updates (or documented
data-blocked empty state); no admin surface; public showcase sanitization
tests green; gates green.

## Deferred (parked, not planned)

- Billing: paid subscriptions / self-serve access (#68)
- Per-subscriber quota enforcement (#69) — logging exists from day 1
- Crypto data sourcing (#70) — `#crypto` placeholder only until then
- URL-fetch optimization and cost dashboards (#71)
- Interactive dashboard (charts, company pages) — post-MVP
- Discord community extras beyond fixed channels (community read-only
  channels, user chat) — post-MVP
- Prediction ledger, RAG — post-MVP
- Bonds macro layer (world/Poland status → bonds vs stocks) — Q25, low
  priority
- OKI live tracking — 2027-01-01 launch
- US market breadth beyond popular large caps — on demand
