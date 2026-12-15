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

- [ ] **2.0 Symbol registry design** — dynamic tracked set: WIG20/WIG80
      constituents, GPW ETFs (incl. kalendarium-driven composition changes),
      US large caps; per-source symbol mapping (GPW ticker ≠ Yahoo symbol);
      admin-manageable; feeds 🔍 per-ticker Yahoo URL generation.
- [ ] **2.1 GPW archive collector** — daily XLS downloads (akcje, indeksy,
      ETF, obligacje) after market close (~17:30 CET); parse (openpyxl) →
      `prices`; raw XLS archived under `data/gpw/` for re-parse; handle
      holiday/no-session days; checksum to skip re-downloads.
- [ ] **2.2 RSS pipeline** — fetchers per portal in `sources-shortlist.md`;
      encoding + CDN gotcha handling; dedupe: url_hash PK + title similarity
      within window; `published_at` vs `collected_at` stored separately;
      content fetch + text extraction (readability) with URL-hash cache;
      per-source parser isolation (one broken feed never blocks others).
- [ ] **2.3 💰 myfund REST client** — ✅ VERIFIED LIVE 2026-11-30 (scout
      report + developer probe). REST v1: paths end `.php`, auth = `apiKey`
      URL query param (NOT header; redact from logs). Flow:
      `getPortfele.php` discovery (6 own wallets confirmed) →
      `getPortfel.php` full scope for daily snapshot (137 KB, prices
      embedded) / `scope=portfel` for cheap triage (785 B); 5-min server
      cache (poll floor); HTTP 200 even on logical errors — branch on
      `status.code`; numbers arrive as hostile strings (+-prefixed,
      `&nbsp;`). Own wallets only — public portfolios NOT reachable (only
      path: user subscribes in-app, untested). Auth from secrets service.
      Official MCP also verified live (OAuth DCR+PKCE, 14 tools incl.
      positions/dashboard/prices/disclosures, 60 reads/min documented,
      tokens in local `.env`): richer than REST — candidate for the
      money-logic tier (Phase 3/4); REST stays the collector tier.
      Holdings model reviewed by `investor` before it feeds suggestions.
- [ ] **2.4 NBP collector** — daily FX table (A), reference rates; into
      `fx_rates` (USD/PLN and EUR/PLN matter for US holdings P/L).
- [ ] **2.5 Scheduler + run log** — APScheduler in-process; job registry with
      per-source jitter; retry + exponential backoff; failure isolation
      (one collector's exception never kills the run); `job_runs` row per
      execution (status, counts, duration, error); admin API to inspect.
- [ ] **2.6 Collection orchestration** — daily full run sequence + per-source
      independent schedules; "collected today" flag per source; stale-source
      detection (no data in N days → flag in run log + briefing note).

Exit criteria: one full run populates prices (GPW + NBP), articles (every
portal), portfolio snapshots (once key exists) — each independently of the
others; killing one source mid-run leaves the rest complete; `job_runs`
shows the whole story; re-running the same day does not duplicate rows.

## Phase 3 — AI intelligence

Goal: the product. Token-tiered analysis → daily briefing in Discord.
Depends on Phase 2 data flowing. 💰 investor reviews before first generation.

- [ ] **3.1 Pre-filter rules engine** — config-driven rules (recency,
      keyword/source weight, symbol relevance, dedupe) that shrink the raw
      set BEFORE any model call; every article gets a rule-verdict row
      (kept/skipped + which rule) — auditability of the token economy.
- [ ] **3.2 Triage tier** — cheap model (per-task model from settings) rates
      filtered articles: relevance/sentiment/actionability; batched N per
      call; per-call cost logged (`job_runs` or `llm_calls` table).
- [ ] **3.3 Synthesis tier** — strong model for company analysis (watchlist-
      driven) and market summary; prompt templates versioned in repo;
      outputs cached by content hash with TTL.
- [ ] **3.4 Content cache** — URL-hash keyed summary cache (skips re-summing
      unchanged content); hit-rate visible in admin.
- [ ] **3.5 💰 P/L engine** — cost basis from myfund holdings × current prices
      (GPW close + NBP FX for USD/EUR positions); realized vs unrealized;
      per-tier (long-term vs savings) aggregation. Model reviewed by
      `investor` before wiring.
- [ ] **3.6 💰 Suggestion engine** — buy/sell candidates + placement logic
      (wrapper limits, horizon, illiquidity) from holdings + market state;
      every template and rule passes `investor` review BEFORE first
      generation run; suggestions carry rationale + downside statement.
- [ ] **3.7 💰 Bond suggestion (LOW priority — last)** — community datasets
      (pinned) + NBP rates → buy/no-buy note. Extend if macro layer arrives.
- [ ] **3.8 Briefing composer** — sections: market overview, watchlist
      companies, portfolio (P/L + suggestions), bonds note; per-channel
      formatting for `daily-briefing`; graceful empty-data days (briefing
      says what's missing, never silent).
- [ ] **3.9 Discord delivery** — webhook client (URL from secrets/env), rate
      limits, retry; delivery failures alert to the same channel.

Exit criteria: end-to-end daily run produces a real briefing in a real
Discord channel from live data; token cost per briefing measured and stored;
zero model calls happen on unfiltered raw sets (assert in tests); every
suggestion template has an investor-review pass recorded; empty day degrades
with a stated reason.

## Phase 4 — Web surfaces

Goal: public showcase + admin config UI. Depends on Phase 1–3.

- [ ] **4.1 Public landing** — sanitized data endpoints + static frontend
      (Vite+React): sources in use, capability highlights, briefings derived
      from tracked PUBLIC portfolios only. Sanitization is enforced by
      endpoint design (public API physically cannot serve strategy data).
- [ ] **4.2 Admin UI** — same frontend, auth-gated section: secrets
      management (add/replace/delete, masked), per-task model config, spend
      dashboard (from `llm_calls`), tracked sets editor (portfolios, portals,
      symbols), company watchlist editor.
- [ ] **4.3 Sanitization tests** — automated check: every public endpoint
      response asserted free of holdings, suggestions, P/L, internal config.
- [ ] **4.4 tsc gate live** — frontend typecheck joins CI gates.
- [ ] **4.5 Secrets cutover** — migrate bootstrap `.env` secrets (myfund API
      key, Discord webhook) into the encrypted secrets DB via the admin UI;
      regenerate the myfund key + recreate the Discord webhook first (both
      were pasted into a chat session); after cutover `.env` keeps only
      `SECRET_MASTER_KEY` + `APP_ADMIN_PASSWORD`; verify precedence (env > DB)
      and masked display.

Exit criteria: public API provably serves zero strategy specifics (4.3
green); admin can manage every knob from the UI without code or direct DB
access; mobile-readable landing.

## Phase 5 — Ops

Goal: deployed on SEOHost, updated by tag, observable. Depends on Phase 1–4.

- [ ] **5.1 Passenger packaging** — `passenger_wsgi.py` app entry, server-side
      `.env` (never in repo), Python 3.13 venv, LiteSpeed static asset
      config; local Passenger-like smoke (gunicorn) to catch env drift.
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
- [ ] **5.5 TLS + subdomain** — marketmind.tomaszbyczek.pl + certificate via
      DirectAdmin (USER side).

Exit criteria: tag → deployed → smoke-green, executed twice end-to-end;
rollback drill done once; a simulated collector failure produces a Discord
alert within its run.

## Deferred (parked, not planned)

- Interactive dashboard (charts, company pages) — post-MVP
- Discord bot + community read-only channels + user chat — post-MVP
- Prediction ledger, RAG — post-MVP
- Bonds macro layer (world/Poland status → bonds vs stocks) — Q25, low
  priority
- OKI live tracking — 2027-01-01 launch
- US market breadth beyond popular large caps — on demand
