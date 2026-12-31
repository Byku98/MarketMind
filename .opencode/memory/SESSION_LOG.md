# MarketMind — Session Log (newest first)

Format per entry:

```
## <date> — <short theme>
**Done:** files/changes
**Gotchas:** anything that cost time
**Branch state:** branch / clean or dirty
**Next:** entry points for the next session
```

## 2026-12-31 — Phase 6.1–6.3 multi-tenant Discord core implemented

**Done:** Branch `feat/multitenant-discord` → PR #100 (covers #58, #59;
partial #60):
- Migration `0010_multitenant_discord.sql`: subscribers (single-owner partial
  unique index, language, role), subscriber_profiles,
  subscriber_tracked_symbols, subscriber_purchases, subscriber_sources,
  subscriber_channel_routes, audit_log; subscriber_id columns on llm_calls
  and job_runs.
- `app/discord/provisioning.py`: `ensure_subscriber` (invite-only first
  interaction upsert, owner-role enforcement/OwnerConflictError),
  `provision_subscriber_channels` creates one private category + exact fixed
  8-channel set (`assistant,purchased,stocks,etfs,bonds,crypto,investors,daily`)
  via Discord REST with privacy overwrites (@everyone denied view;
  subscriber view/read only, no manage/send; bot send/manage), idempotent/
  resumable, routes stored in `subscriber_channel_routes`;
  `resolve_owner_routes`/`get_subscriber_language`/`record_audit`.
- `app/discord/interactions.py`: `POST /discord/interactions` Ed25519
  signature verification (timestamp + raw body), PING, immediate deferred
  ack (type 5) + background follow-up PATCH via interaction token; command
  surface `/track`, `/purchase`, `/source`, `/investor`, `/myfund`,
  `/settings`, `/config`, `/status` with option validation, guild binding,
  owner role check, audit row per mutation, `/settings language` update,
  `/myfund link` refuses channel secrets (Phase 6.6 modal), source/investor
  requests recorded for owner review; `register_commands` helper using
  `DISCORD_APPLICATION_ID`; no Gateway websocket.
- Delivery uses DB-provisioned owner routes (`subscriber_channel_routes`)
  when env `DISCORD_CHANNEL_ROUTES` is absent; webhook remains optional
  legacy fallback only. Composer resolves owner language preference.
- Settings/.env.example: `DISCORD_APPLICATION_ID` optional; webhook/routes
  explicitly legacy-optional (bot token + provisioning is production path).
- Tests `tests/test_multitenant_discord.py` 10 cases (owner uniqueness/
  language, exact provisioning set + overwrites + idempotence + two
  subscribers, DB-route delivery, composer language, signature ping/401,
  deferred ack/follow-up, command mutations/audit/config/source/status,
  wrong guild + provisioning failure, register_commands); migration test
  0010; HTTP-import allowlist updated; full suite **208 passed**; ruff clean.
- Docs: roadmap 6.1/6.2 done, 6.3 core + remaining fan-out; architecture
  module/DB/config/delivery rows; TODO index.

**Paused for next session:** user is away; branch preserved unmerged.
**PR #100 reviewer verdict: FAIL** (reviewed at `07224d9`; 208 passed, ruff
clean). Findings to fix next session before merge:
1. Deferred ACK must include ephemeral flags 64 (`{"type":5,"data":{"flags":64}}`);
   current replies become public.
2. Signature verification needs timestamp freshness window (~5s) / replay
   protection.
3. `_parse_decimal` unbounded exponent DoS (`1e999999999` then `format(...)`);
   bound exponent/digits.
4. Invite-only onboarding not enforced: any guild member auto-enrolled and
   auto-provisioned on any command; `active` unused; `DISCORD_GUILD_ID` unset
   fails open (accepts any guild/DM). Require guild binding fail-closed + gate
   provisioning on explicit invite/approval (`/start` or owner-approved row).
5. Follow-up content limit uses code points not UTF-16; check/log
   non-2xx follow-up failures.
6. Mutations + audit rows not atomic (two commits); injected `now` not
   propagated to handlers/audit.
7. Provisioning no 429/retry; category_id not persisted until first channel
   route -> retry creates orphan categories; test resume after mid-failure.
8. `register_commands` uses global commands, not guild-scoped; not wired to
   any entry point/CLI; transport errors not wrapped.
9. `/purchase`: missing `purchased_at` option; edit silently ignores invalid
   qty/price; free-form symbol/currency; reply mentions not suppressed
   (`allowed_mentions: {"parse":[]}`).
10. Owner role never downgrades; unset owner role means no owner; catch
    `sqlite3.IntegrityError` from single-owner partial index as
    OwnerConflictError.
11. Audit gaps: subscriber/channel provisioning not audited; no-op track
    add/remove still audited; `/source request` stores raw URL/name
    (could contain credentials) in audit payload.
12. Migration 0010 `llm_calls.subscriber_id`/`job_runs.subscriber_id` lack FK
    and indexes.
13. Layering: composer imports discord/provisioning (httpx transitively);
    move owner-language helper to neutral module. Delivery `{}` routes now
    falls through to DB routes.
14. Test gaps: ACK shape/flags, replay, decimal DoS, cross-subscriber
    isolation, provisioning resume/429, audit timestamps, exact allowlist.
15. Docs/config drift: Settings comment claims secrets-service DB override
    but interactions/delivery read Settings directly; add README/ops note
    for command registration + Discord Portal interactions URL.

Pending user env to fill in server `backend/.env` next time:
- LLM: `LLM_BASE_URL=https://openrouter.ai/api/v1`, `LLM_API_KEY`,
  `LLM_MODEL_TRIAGE`, `LLM_MODEL_SYNTH` (optional `LLM_MODEL_SUMMARY`,
  `LLM_PROVIDER`, `LLM_PRICE_INPUT_PER_MTOK`, `LLM_PRICE_OUTPUT_PER_MTOK`).
- Discord bot-only (no webhook!): `DISCORD_BOT_TOKEN`, `DISCORD_PUBLIC_KEY`,
  `DISCORD_GUILD_ID`, `DISCORD_OWNER_ROLE_ID`, optional
  `DISCORD_APPLICATION_ID`; leave `DISCORD_DAILY_BRIEFING_WEBHOOK` and
  `DISCORD_CHANNEL_ROUTES` empty — bot provisioning creates channels and DB
  routes on first interaction.
- Discord Developer Portal: bot scope + `applications.commands`; permissions
  Manage Channels, Manage Roles, View Channels, Send Messages, Embed Links;
  bot role above managed roles/members; commands registered; interactions
  URL `https://marketmind.tomaszbyczek.pl/backend/discord/interactions`.
- Production release tag still needs explicit user approval; not deployed
  yet (production remains `v0.2.0`).

**Gotchas:** composer/briefings remain owner-scoped; multi-subscriber feed
fan-out + per-subscriber briefings still pending #60/#63. `/myfund link`
needs Phase 6.6 modal/key flow; `/source request` and `/investor request`
only audit pending owner review UI. Bot invite needs Manage Channels +
Manage Roles + View Channels/Send Messages/Embed Links; interactions
endpoint URL must be set in Discord Developer Portal using server public key;
`DISCORD_CHANNEL_ROUTES` is no longer needed with bot provisioning. User
confirmed bot mode only (no webhook).

**Branch state:** `feat/multitenant-discord` → PR #100 (squash, open, not
merged; reviewer gate pending); production `v0.2.0`; working tree clean.

## 2026-12-31 — Bond screening note implemented (#34 investor gate)

**Done:** Phase 3.7 (#34, last Phase 3 item) on `feat/bond-suggestion` → PR #99:
- Market-scout verified sources live; investor gate verdict **PASS on
  scope / CHANGES REQUIRED framing** implemented: no literal buy/no-buy;
  three states `review_candidate` / `no_clear_case` / `insufficient_data`;
  no ranking, no LLM.
- `app/bonds/note.py`: exact Decimal engine; first-period spreads vs NBP ref
  and CPI yoy; margin component only (never folded/numeric); constants
  MIN_SPREAD_PP 0.25, MIN_MARGIN_PP 0.50, LOCKED_FEE_PLN 50.00 (6m maturity
  exception); sale window closed/unknown; missing field/conflict/benchmark
  gating; all-insufficient/all-source-down suppresses whole note; offer
  month mismatch suppresses stale; category-specific downside (inflation/
  ref/fixed); mandatory disclaimer; forbidden-wording-safe PL/EN; content
  hash; `bond_notes` persistence migration 0009 (same-day idempotent).
- `app/collectors/bonds.py`: official offer pages (`obligacjeskarbowe.pl` 8
  slugs) primary + pinned community cache commit 78b972c cross-check/
  fallback (fee/margin; conflicts -> source_conflict); NBP ref XML; GUS CPI
  yoy CSV (cp1250, stale >2 months); offer_month derived from sale windows;
  nb job `bond_note` cron 07:00 Europe/Warsaw + 300s jitter (default jobs 12,
  excluded from collection cycle).
- Composer un-degrades `#bonds` with current-month note; stale/missing shows
  degraded reason; no duplicate in #daily.
- Tests `tests/test_bonds.py` 19 cases; migration 0009 + exact job sets;
  full suite **198 passed**; ruff clean. Live re-smoke 2026-12-31 with shipped
  `Accept: */*`: all sources parsed, no errors; 4 review candidates, TOS
  sale window closed (official ended 30.12), ROR/DOR margin below, OTS
  `insufficient_data` `source_conflict` (official no early-redemption fee vs
  pinned feed 99.99).
- Reviewer verdict FAIL; all findings fixed: NBP `Accept` header changed to
  `*/*` (406 blocker) + mock header contract test; official offer pages now
  parse early-redemption fee primary (current regime/no-fee), pinned feed
  cross-check/fallback with fee conflict -> source_conflict; month-end-aware
  6-month clamp; rollover mode tie prefers current month; `#bonds` composer
  strips duplicate inner header; insufficient rows no longer
  render spreads, non-insufficient rows render only own category benchmark;
  test hygiene/boundary/rollover tests added; docs corrected after re-smoke.

**Gotchas:** new-month series rely on official page for fee/margin now; DOR
numeric margin is not on official page and comes from feed keyed by series
code, so DOR stays `insufficient_data` for new months absent from the pinned
cache until the feed/emission-letter source is updated; OTS currently
conflicts (official says free early redemption, pinned cache 99.99) and is
reported as `source_conflict` rather than picking a winner; TOS Dec sale
window ends 30.12; no free retail yield/secondary prices; community repo has
no license (attribution documented).

**Branch state:** `feat/bond-suggestion` → PR #99 (squash); production `v0.2.0`.

**Next:** Reviewer gate #34; merge/close; Phase 3 code complete. Release tag
still blocked on server LLM/Discord env + user OK.

## 2026-12-31 — Deterministic suggestion engine implemented (#33 investor gate)

**Done:** Phase 3.6 (#33) on `feat/suggestion-engine` → PR #98:
- Investor review ran before wiring: verdict **PASS on scope / CHANGES
  REQUIRED on guardrails → all implemented**: deterministic
  review-candidate-only engine, no LLM; wallet names never infer
  tiers/wrappers; contribution room never computed (static caps only with
  verify caveat); percentage P/L alone never a trigger.
- `app/portfolio/suggestions.py`:
  - `generate_suggestions(report, watchlist, syntheses, now)` pure
    deterministic engine + `load_watchlist_data` SQLite loader +
    `evaluate_and_persist_suggestions`; stable IDs sha256(rule|subject|day)
    truncated 16; bilingual title/rationale/downside; `not_suggested`
    explicit reasons; evaluation counts reconcile `evaluated == candidates
    + none`; priority/dedup/caps (5 total, 3 watchlist, suppressed count);
    `validate_item` rejects empty-downside items.
  - Gating: unassigned tier → `PLACEMENT_PRECONDITION_UNASSIGNED_TIER` +
    not_suggested unassigned_tier; snapshot_stale wallet suppressed;
    stale/prior price → price_stale; missing/stale FX; cost/currency/source
    conflicts → data_blocker; zero/negative units; bonds valuation change;
    foreign FX caveat; coverage <80% suppresses concentration/currency as
    insufficient_coverage.
  - Warnings: concentration ≥35% aggregated across wallets, non-PLN
    currency ≥50%, tier-instrument mismatch, bond-savings liquidity note,
    coverage incomplete; watchlist candidates need fresh price/FX + ≤3-day
    synthesis with key_points/risks (max 3, excluded if concentrated).
  - `evaluate_placement`: conditional wrapper notes; wrapper omitted →
    regular taxable default; IKE/IKZE only with long tier + ≥60m horizon;
    static 2026 caps 28,260/11,304/16,956 PLN; used room not tracked; OKI
    never proposed + launches 2027-01-01 note; bond tenor caveat.
  - `persist_suggestions`: migration 0008 `suggestions` table; active/
    resolved anti-spam; content change or 7-day cooldown re-emit; one
    resolved note; same-day idempotent today_active for composer.
  - `format_suggestions_section`: required disclaimer footer, counts,
    suppressed count, as-of dates.
- Composer wiring: `#purchased` gets holding blockers/placement/tier/
  concentration notes; `#daily` gets watchlist + currency warnings; P/L
  sections preserved; empty-day behavior preserved.
- Tests: `tests/test_suggestions.py` 23 cases covering all investor
  mandatory edges + review fixes (day-2 active visibility, date-normalized
  material + cooldown branch, resolved_today same-day/rendering, currency
  rule, low-coverage watchlist exclusion, IKE gating, 36m wording, PL
  format, multi-tenant PK, row pruning, cap-suppressed reconciliation).
  Migration 0008 tests; full suite **179 passed**; ruff clean. Live myfund
  smoke: 16 holdings all unassigned/no FX → only precondition + coverage
  warning, 0 candidates, explicit reasons.
- Reviewer verdict FAIL; all findings addressed: material signature
  normalizes date-only fields and `today_active` carries all current active
  items (no daily spam / no silent 7-day gap; cooldown reachable); footer
  shows section shown count + overall counts (no double count / duplicate
  heading); placement notes wired into composer from assigned holdings;
  IKE/IKZE gating only long tier >=60m; watchlist concentration exclusion
  computed independently of coverage suppression; cap-suppressed eval rows
  become `suppressed_cap`; resolved rows pruned per subject + `resolved_today`
  survives same-day reruns; composite PK `(subscriber_id, id)`; user-facing
  coverage/suppressed wording translated with no raw rule/issue codes;
  single OKI note; Polish placement labels + 13–59m horizon wording;
  removed dead labels/append; optional precomputed report passed to
  evaluation; tests strengthened.
- Docs: roadmap 3.6 implemented + deferred; architecture module/DB sketch;
  TODO index; live issue comment with investor verdict.

**Gotchas:** tiers remain NULL until owner assigns → suggestions show only
placement precondition + data/coverage notes (no tier warnings); FX rows
needed for foreign holdings coverage. Composer generates/persists
suggestions on compose; first daily run emits, same-day reruns show same
items, later days rely on change/cooldown. Deferred: sizing/cash/limits
tracking/OKI live/risk profile/realized tax/bond ladder/volatility filters
all tied to #63/6.6/later.

**Branch state:** `feat/suggestion-engine` → PR #98 (squash); production `v0.2.0`.

**Next:** Merge PR #98/#33 after review fixes commit; then #34 low
priority; Phase 3 release still blocked on server LLM/Discord env + user OK.

## 2026-12-31 — Snapshot unrealized P/L engine implemented (#32 investor gate)

**Done:** Phase 3.5 (#32) on `feat/pl-engine` → PR #97:
- Investor review ran before wiring; verdict **CHANGES REQUIRED → all
  conditions implemented**: snapshot unrealized P/L only; realized P/L
  explicitly `null` (`no_transaction_ledger`, deferred to #63/6.6); no
  historical/lot FX guessing; current-FX P/L labelled as translation; true
  base total return null (`no_lot_fx_history` for foreign); owner-assigned
  tiers only with `unassigned` bucket; missing/stale/ambiguous data never
  zeroed; bonds labelled valuation change; raw `zysk` never used.
- `app/portfolio/pl.py` exact Decimal engine: cost from `wartoscZakupu` /
  units × `cenaZakupu` with conflict detection + alternatives; price
  priority GPW same-date close → same-day myfund snapshot → prior close ≤4
  days flagged; NBP FX on/before price date ≤4 days (never 1.0); coverage
  counts for value and P/L separately; duplicates kept per wallet and
  aggregated per tier `(ticker, currency)`; `symbol_mappings` myfund
  resolution; `unrealized_pl_pln_current_fx` + total-return null fields.
- `app/portfolio/format.py` PL/EN wording guardrails wired into composer
  `#purchased` (detailed) and `#daily` (P/L summary); suggestions still
  stated unavailable (tracked #33).
- Live myfund semantics check: 16 holdings (3 currencies, 4 bonds) —
  `wartoscZakupu == units × cenaZakupu` and `wartoscWaloru == units ×
  closeWaloru` consistent 16/16; live sync smoke had 0 cost/valuation
  issues, only expected `fx_missing` without FX rows.
- Tests: `tests/test_pl.py` 18 cases covering the investor mandatory list
  (gain/loss/tier-summed pct, zero/negative units, non-positive avg cost,
  missing cost/price, stale/prior close, weekend FX, missing/stale FX,
  cost conflict, duplicate wallets/tiers, unassigned, bonds, unknown
  symbols, blank/non-PLN currency, source conflict + latest snapshot,
  mapping, format/composer PL/EN) + review-note fixes (mixed coverage
  P/L-covered subtotal, currency conflicts, unsupported-base tier counts,
  invalid/stale snapshot, GPW vs myfund conflict propagation, Polish
  decimal formats, detail value visibility). Full suite **156 passed**;
  ruff clean.
- Reviewer verdict PASS-WITH-NOTES; all concrete notes fixed: reconciled
  `pnl_covered_market_value_pln` display, `invalid_as_of` issue, GPW-branch
  myfund conflict propagation, no FX fallback on missing date, price-date
  FX wording, narrower bond classification, stale snapshot warning,
  extra tests, formatter shows known value with P/L withheld and no
  "— PLN" leak for unsupported-base positions.
- Docs: roadmap 3.5 implemented + remaining scope; architecture module map;
  TODO #32 entry; issue comment records review verdict.

**Gotchas:** Investor gate is satisfied for v1 engine but realized P/L,
true PLN total return, daily gains/losses change and manual ledger are
explicitly deferred to #63/6.6; do not infer them from `zysk` fields.
`portfolios.tier` remains NULL for now → all positions land in the
`unassigned` bucket until owner assigns tiers (no wallet-name heuristic).

**Branch state:** `feat/pl-engine` → PR #97 (squash); production `v0.2.0`.

**Next:** Merge #97/#32; then #33 suggestion engine (investor gate);
server LLM/Discord env + Phase 3 release still pending user action (#24).

## 2026-12-31 — Discord briefing delivery implemented (#36 code; live smoke pending)

**Done:** Phase 3.9 (#36 code) implemented on `feat/discord-delivery` →
PR #96 (issue stays OPEN until real Discord smoke):
- Migration `0007_briefing_delivery.sql` — briefings delivery_attempts,
  delivered_at, delivery_error.
- `app/discord/delivery.py` — bot REST client (`DISCORD_BOT_TOKEN`,
  `DISCORD_CHANNEL_ROUTES` JSON map → `/api/v10/channels/{id}/messages`);
  owner/legacy single-channel webhook fallback
  (`DISCORD_DAILY_BRIEFING_WEBHOOK`); 1900-char chunking; 429 retry_after +
  5xx/network exponential backoff retries; same-channel failure alert
  (webhook fallback); statuses composed/empty → sent/failed; attempts/
  delivered_at/error persisted; secrets never in errors/rows; no config
  raises only when pending rows exist.
- Settings/.env.example add DISCORD_BOT_TOKEN/PUBLIC_KEY/OWNER_ROLE_ID/
  GUILD_ID/CHANNEL_ROUTES; scheduler `briefing_delivery` cron 19:10
  Europe/Warsaw + 120s jitter, 2 retries (default jobs 11; collection cycle
  excludes it).
- Tests: `tests/test_discord_delivery.py` (webhook chunks/state/rerun no-op,
  bot routing + 429 retry, failed bot delivery alert same channel + failed
  state, no pending/no config, invalid routes, job registration); review-fix
  tests: webhook failure alert swallowed, bot alert webhook fallback +
  missing-route alert, explicit day scoping + scheduler backlog sweep, 429
  body-only retry_after, non-retryable 401 single attempt, failed-row retry,
  UTF-16 chunking, run_job partial counts; migration tests 0007; **138
  passed**; ruff clean.
- Review FAIL fixes: docs committed (roadmap 3.8/3.9 + restored Phase 3
  exit criteria, design-tree #daily settled, TODO #36 entry, architecture
  rows, no mojibake); failed rows retried while `delivery_attempts < 5` and
  scheduler run sweeps earlier pending/late rows (explicit day stays scoped);
  inline retry base 5s + job-level retries 0; exact attempt accounting via
  exception.attempts; missing route alerts webhook fallback; route values
  stripped; bot-token-without-routes config warning; missing-route attempts
  counted; removed dead code; UTF-16 chunking limit 1900; alert wording notes
  partial possible; Phase 6 alert-fallback caution documented.
- Docs: roadmap 3.9 code note + exit still open; architecture DB/config/
  scheduler rows; TODO pending Discord env note; #24/#36 comments.

**Gotchas:** Local `.env` has only owner webhook; server `.env` needs
Discord webhook or bot token+routes before real live smoke; per-subscriber
routing/cost tagging belongs Phase 6.3/#63; composer statuses composed/
empty are consumed by delivery.

**Branch state:** `feat/discord-delivery` → PR #96 (squash); production
`v0.2.0`.

**Next:** Reviewer gate on #36; then live Discord smoke once server Discord
env configured + Phase 3 release; Batch 2 remaining investor-gated #32/#33;
Phase 5 ops; Phase 6 Discord multi-tenant.

## 2026-12-31 — Briefing composer implemented (#35)

**Done:** Phase 3.8 (#35) implemented on `feat/briefing-composer` → PR #95:
- `app/briefing/composer.py` — composes `briefings` rows per fixed channel
  (`daily`, `stocks`, `etfs`, `bonds`, `purchased`) from fresh market +
  company synthesis outputs (companies split by stock/etf asset_class),
  adds stale/missing source notes from `collection_status`, states missing
  sections explicitly in Polish/English: bonds (#34) and portfolio P/L +
  suggestions (#32/#33 investor gate) degraded with reasons; empty channels
  get non-empty payload text + status `empty` + `reason_if_empty` (never
  silent); composed channels status `composed` (delivery #36 marks
  sent/failed); idempotent per (date, channel).
- `app/scheduler/jobs.py` — `briefing_daily` cron 19:00 Europe/Warsaw +
  300s jitter, 2 retries (default jobs 10; collection cycle excludes
  AI/briefing jobs).
- Tests: `tests/test_briefing.py` (sections/channels/etf split, degraded
  user-facing bond/portfolio/investor reasons, stale note with human source
  names, idempotent rerun + sent status preserved, empty day pl/en reasons +
  unknown language fallback, fresh sources omit stale note, expired
  synthesis ignored, datetime→Warsaw date, job registration); ETF synthesis
  reachability test; **127 passed**; ruff clean.
- Review FAIL fixes: synthesis now accepts stock+ETF watchlist symbols so
  `#etfs` is reachable in production; subscriber-facing strings are
  user-level pl/en labels (no issue numbers/phase jargon/raw source keys;
  myfund staleness not shown in market channel); composer writes 6 channels
  including investors; never overwrites sent/failed rows; localized
  points/risks/empty text; payload has generated_at + composer_version;
  unknown language falls back to pl consistently; datetime day converted to
  Warsaw date; all-empty day job status partial; fresh-source/expiry tests;
  owner-scoped deferral documented + #60 comment.
- **Open decision before merge:** `#daily` channel mapping (design-tree says
  gains/losses summary; composer currently routes market overview/macro to
  #daily) — awaiting user choice.
- Docs: roadmap 3.8 checked with scope note, architecture module/scheduler/
  DB notes, TODO index.

**Gotchas:** portfolio section deliberately no P/L/suggestions yet
(investor gate #32/#33); bonds note until #34; language labels pl/en
while synthesis text language depends on synthesis prompt (currently
Polish). Delivery #36 reads `briefings` where status `composed`/`empty`.

**Branch state:** `feat/briefing-composer` → PR #95 (squash); production
`v0.2.0`.

**Next:** Batch 2 final — #36 Discord delivery (bot REST client, env token,
rate-limit/retry, failures alert); then investor-gated #32/#33; ops
#42-#44; Phase 6 Discord.

## 2026-12-31 — Content summary cache implemented (#31)

**Done:** Phase 3.4 (#31) implemented on `feat/content-cache` → PR #94:
- Migration `0006_content_summaries.sql` — `content_summaries` (url_hash PK,
  content_hash, summary, model, prompt_version summary-v1, timestamps).
- `app/ai/content_cache.py` — kept current-version prefilter articles only;
  cache key url_hash + sha256 content text; unchanged = hit (zero model
  calls); misses batched 10 per cheap-model call (`LLM_MODEL_TRIAGE`, task
  `summary` via budget gateway); strict JSON validation; changed content
  re-summarized/upserted; per-batch failure isolation (partial); cumulative
  hit/miss/run stats persisted in `settings.content_cache_stats`;
  `content_cache_stats()` helper for owner `/status` (#59).
- `app/scheduler/jobs.py` — `content_cache` interval 60 min + 240s jitter,
  2 retries; default jobs now 9; collection cycle excludes AI jobs.
- Tests: `tests/test_content_cache.py` (summarize once + rerun zero calls,
  changed content only re-summarizes changed URL, skipped/old-version
  excluded, batch failure isolation, missing config, validation, stats,
  job registration); review-fix tests: prompt-version invalidation, all
  205-article scan (no starvation), content_hash refresh, failed-batch spend
  accounting; migration tests 0006; **121 passed**; ruff clean.
- Review PASS-WITH-NOTES fixes: cache hits require content_hash +
  prompt_version match (prompt bump re-summarizes); removed fixed top-200
  window (all kept articles oldest-first); failed-batch tokens/cost counted
  in job counts; stats misses = successful fills; optional
  `LLM_MODEL_SUMMARY` with triage fallback; zero-candidate runs recorded;
  docs/config table/migration table coverage fixed.
- Docs: roadmap 3.4 checked, architecture module/DB/scheduler rows, TODO.

**Gotchas:** summary cache uses its own content hash (not mutable
articles.content_hash); skipped/old-version verdicts never summarized;
hit-rate persists across runs (hits include repeated unchanged checks);
needs same `LLM_MODEL_TRIAGE` config as triage (#24 pending prod note).

**Branch state:** `feat/content-cache` → PR #94 (squash); production
`v0.2.0`.

**Next:** Batch 2 — #35 briefing composer, #36 Discord delivery; investor-
gated #32/#33. Then Phase 5 ops (#42-#44), Phase 4 web, Phase 6 Discord.

## 2026-12-31 — Synthesis tier implemented (#30)

**Done:** Phase 3.3 (#30) implemented on `feat/synthesis-tier` → PR #93:
- `app/ai/synthesis.py` + migration `0005_synthesis_outputs.sql` — strong
  model (`LLM_MODEL_SYNTH` via budget gateway, `task="synthesis"`) generates
  market summary + watchlist company analyses from triaged articles ONLY
  (`triage_json IS NOT NULL`, top 20 by relevance) + live Phase 2 data
  (latest GPW index closes, NBP USD/EUR rates, per-company price history);
  prompt templates versioned (`synthesis-v1`); strict JSON output
  `{text,key_points,risks}` validation; outputs cached by sha256 input +
  prompt_version with TTL (6h default) in `synthesis_outputs`; cache hit
  skips model call; new input/expiry regenerates; invalid output raises
  without caching while cost stays in `llm_calls`; empty work skips without
  needing config; `get_latest_synthesis` helper for briefing composer.
- Watchlist resolution: explicit → settings `synthesis_watchlist` JSON →
  holdings stock ticker fallback (max 10).
- `app/scheduler/jobs.py` — `synthesis` interval 60 min + 300s jitter,
  2 retries; default jobs now 8; collection cycle excludes AI jobs.
- Tests: `tests/test_synthesis.py` (triaged-only prompt payload, market +
  company generation/costs, cache hit/input change/TTL expiry, invalid
  output, empty skip/missing config, watchlist resolution, job
  registration); review-fix tests: real seed headline indices + gpw_xls date
  scoping, holdings PKO→PKOBP mapping, rejected/stale triaged exclusion +
  company pool beyond top-20, per-subject failure isolation + open-tx
  LlmBudgetError propagation, expired cache pruning; migration tests 0005;
  **116 passed**; ruff clean.
- Review FAIL fixes: market summary uses only headline indices
  (WIG20/WIG30/WIG/MWIG40/SWIG80/WIG140) at latest gpw_xls date; watchlist
  fallback resolves real myfund holdings (mapping/compact/unique prefix);
  synthesis pool requires prefilter kept+current-version+fresh; full triaged
  pool used per company; skipped/failed company statuses in counts;
  per-subject failure isolation (partial); expired cache pruning +
  `get_latest_synthesis` fresh-only by default; docs count/config fixed.
- Docs: roadmap 3.3 checked, architecture module/DB sketch/scheduler rows,
  TODO index.

**Gotchas:** `synthesis_outputs` cache key is input hash + prompt version;
TTL 6h default; strong model sees only triaged articles + market data (raw
untriaged articles never in prompt). `synthesis_watchlist` settings JSON
falls back to held stock tickers when unset. Strong model config
`LLM_BASE_URL`/`LLM_API_KEY`/`LLM_MODEL_SYNTH` pending on prod (#24 note).

**Branch state:** `feat/synthesis-tier` → PR #93 (squash); production
`v0.2.0`.

**Next:** Batch 2 — #31 content cache, #35 briefing composer, #36 Discord
delivery; investor-gated #32/#33.

## 2026-12-31 — Triage tier implemented (#29)

**Done:** Phase 3.2 (#29) implemented on `feat/triage-tier` → PR #92:
- `app/ai/budget.py` — single LLM gateway (OpenAI-compatible
  `/chat/completions` via httpx; no other module talks to a provider):
  logs every call/attempt to `llm_calls` (task/model/tokens/cost_est) and
  commits the cost row immediately; cost_est from provider `usage.cost` or
  configured per-MTok prices; key never in errors; invalid/missing config
  raises `LlmNotConfiguredError`.
- `app/ai/triage.py` — consumes ONLY `prefilter.articles_for_triage()`
  (kept/fresh/untriaged); batches 10 articles/call with `LLM_MODEL_TRIAGE`;
  strict JSON validation (relevance 0-1, sentiment -1..1, actionability
  0-1, exact url_hash set), stores `articles.triage_json` with
  `triage-v1` prompt version, marks `triaged_at`, commits per batch;
  invalid output raises `TriageResponseError` for runner retry while cost is
  already logged.
- Settings: optional `LLM_PRICE_INPUT_PER_MTOK`/`LLM_PRICE_OUTPUT_PER_MTOK`
  (cost fallback), `.env.example` updated.
- `app/scheduler/jobs.py` — `triage` interval 60 min + 180s jitter, 2
  retries; default jobs now 7; collection cycle excludes prefilter/triage/
  stale.
- Tests: `tests/test_triage.py` (gateway request/cost/usage-cost override/
  error logging+redaction/transaction contract/missing price cost None,
  batched ratings + `llm_calls` rows + kept-only gate + cursor, strict
  response validation + code fences, multi-batch failure keeps paid batch,
  missing config with pending articles, title/content caps, no direct LLM
  imports across app except budget/collectors, job registration);
  `tests/test_prefilter.py` digit-variant dedupe coverage; **107 passed**;
  ruff clean.
- Review PASS-WITH-NOTES fixes: triage `max_tokens=2500`, reason cap 120,
  title cap 300; budget parses usage/cost before content validation and logs
  billed tokens on malformed 200s; ledger requires no open transaction
  (guard) and commits cost immediately; `httpx.InvalidURL` wrapped; AST
  guard walks all app modules except budget/collectors; architecture config
  table adds LLM_PRICE_* and notes global `llm_calls` until Phase 6.1.
- Docs: roadmap 3.2 checked, architecture budget/triage module + scheduler
  rows, TODO index, #24 pending LLM env note.

**Gotchas:** provider keys/LLM config still in server `.env` only
(`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL_TRIAGE` pending on prod).
`run_triage` requires config only when there are kept articles; empty
queue is a no-op. Cost ledger commits per call so failed later batches do
not erase spend; triage commits per batch so paid results stay triaged.

**Branch state:** `feat/triage-tier` → PR #92 (squash); production
`v0.2.0` (Phase 3 not deployed yet).

**Next:** Batch 2 continues — #30 synthesis tier, #31 content cache (note
triage prompt/article content cache), #35 briefing composer, #36 Discord
delivery; investor-gated #32/#33.

## 2026-12-31 — Pre-filter rules engine implemented (#28; Phase 3 started)

**Done:** Phase 3.1 (#28) implemented on `feat/prefilter-rules` → PR #91:
- `app/ai/prefilter.py` — zero-token rules engine: recency (published_at
  fallback collected_at), oldest-first normalized-title dedupe, active stock
  symbol case-sensitive token/bigram matching (PKO BP → PKOBP), source
  weights + whole-word keyword/macro weights + negative noise penalties;
  symbol bonus never bypasses min_score/penalties; `min_score` decides
  kept/skipped.
- Migration `0004_prefilter_verdicts.sql` — one `prefilter_verdicts` row per
  article (`url_hash` PK/FK, `rule_set_version`, `decision`, `rule`,
  `score`, `reasons_json`, `decided_at`, `triaged_at`), upsert idempotent.
- Pending selection: missing/old-version verdicts oldest-first with
  `batch_limit` (backlog doesn't starve); config `prefilter_config` JSON
  merges over defaults and validates finite non-negative weights; map
  partial overrides keep defaults.
- `articles_for_triage()` kept-only/fresh/untriaged read model for later
  tiers; `mark_triaged()` cursor; no LLM client imports/called.
- `app/scheduler/jobs.py` — `prefilter` interval 60 min + 120s jitter,
  2 retries; default jobs now 6; collection cycle excludes prefilter/stale.
- Review FAIL fixed before merge: real seed catalog symbol false positives
  (stock-only case-sensitive token/bigram matching, bonus subject to score
  threshold/negative penalties), verdict window starvation (pending join +
  batch), dedupe newest-wins → oldest-first, mutable content_hash removed,
  whole-word keywords, triage cursor/freshness/version, config merge +
  validation, dead code/docs.
- Tests: `tests/test_prefilter.py` (rule verdicts, seed-catalog noise,
  negative-penalty symbol, dedupe precedence/similarity, recency fallback,
  batch backlog/version refresh, triage cursor/freshness, config merge/error,
  no LLM/HTTP imports, job registration); migrations updated (0004);
  **95 passed**; ruff clean.
- Docs: roadmap 3.1 checked, architecture module/scheduler rows, TODO index.

**Gotchas:** active-symbol matching uses compact uppercase text so "PKO BP"
matches ticker `PKOBP`; token economy audit is the `prefilter_verdicts` row
(kept/skipped + rule + score + reasons). Keyword/negative matching is
substring-based config stems (e.g. `inflacj`, `giełd`, `kryptowalut`).
`articles_for_triage()` must stay the only gateway for #29+.

**Branch state:** `feat/prefilter-rules` → PR #91 (squash); production
still `v0.2.0` (no release tag for Phase 3 yet).

**Next:** Batch 2 Phase 3 — #29 triage tier, #30 synthesis tier, #31 content
cache, #35 briefing composer, #36 Discord delivery; investor-gated #32 P/L,
#33 suggestions.

## 2026-12-31 — v0.2.0 released: Phase 2 collectors live

**Done:** Bumped version 0.2.0 (PR #89, reviewer PASS-WITH-NOTES; merged
`4e751ef`) and pushed tag **`v0.2.0`** on `main` after user approval.
Release pipeline run `52946580598` **all green** (Gates, Package, Create
GitHub Release, Deploy FTP, Smoke). User restarted the app in DirectAdmin;
`GET https://marketmind.tomaszbyczek.pl/backend/health` → 200
`{"status":"ok","db":"ok","secrets":"ok","env":"production","version":"v0.2.0"}`.
Server deps confirmed installed (`xlrd 2.0.2`, `feedparser 6.0.14`,
`readability-lxml 0.9`, `lxml 6.2.1`) and owner `MYFUND_API_KEY` added to
server `backend/.env` before tag; both pending-user-action notes resolved
and commented on #24. Docs close-out branch `docs/release-v0.2.0`:
README live v0.2.0, deploy.md status, roadmap 5.1 note, TODO pending rules
resolved, session log.

**Gotchas:** Server `requirements.txt` was still v0.1.0 before deploy, so
`pip install -r requirements.txt` initially showed nothing new — explicit
package install was needed pre-tag. Release smoke matches tag version
`v0.2.0` (`build_info.json`), not pyproject/FastAPI metadata. Prod first
boot applied migrations 0002/0003 automatically; `/health` db ok. Scheduled
jobs (`nbp_fx_daily` 13:00, `rss_fetch` hourly, `gpw_xls_daily` 18:15,
`myfund_sync` 18:30, `stale_source_check` 21:00 Europe/Warsaw) will fire
from the restarted Passenger process.

**Branch state:** `main @ 4e751ef` plus tag `v0.2.0`; docs release close-out
via PR #90; Phase 2 (#10–#16 + #79) done and live.

**Next:** Batch 2 — Phase 3 AI (#28 pre-filter → #29 triage → #30 synthesis
→ #31 content cache → #35 briefing → #36 Discord delivery; investor-gated
#32 P/L + #33 suggestions). Watch first prod scheduled runs via logs/job
status.

## 2026-12-31 — Collection orchestration implemented (#16; Phase 2 complete)

**Done:** Phase 2.6 (#16) implemented on `feat/collection-orchestration` →
PR #88 (Phase 2 sub-issues #10–#16 all done):
- `app/collectors/orchestration.py` — `collection_status` computes
  per-source last_date / age_days / collected_today / stale for `gpw_xls`,
  `nbp`, `rss`, `myfund` (default stale thresholds 4/5/2/3 days,
  overridable); `stale_source_check_job` returns partial when any source
  stale; `run_collection_cycle` runs all collectors with isolated
  `job_runs` rows + failure isolation.
- `app/collectors/nbp.py` — `collect_nbp_daily_job` catches up last 5
  weekdays via dated endpoint (late publication picked up next run; per-date
  savepoints commit before next fetch); `collect_nbp_job` wraps it.
- `app/collectors/gpw_xls.py` — `collect_gpw_daily_job` catches up last 5
  weekdays missing from `prices` (per-date savepoints commit each day before
  next network fetch — no write lock across I/O; inner status/no_data
  recorded; all-failed raises).
- `app/collectors/calendar.py` — shared `recent_weekdays` helper.
- `app/scheduler/jobs.py` — `stale_source_check` cron 21:00 Europe/Warsaw
  + 300s jitter, 2 retries (default jobs now 5: gpw_xls_daily, rss_fetch,
  myfund_sync, nbp_fx_daily, stale_source_check).
- Tests: `tests/test_orchestration.py` (status thresholds/overrides/
  missing sources, Warsaw midnight rollover, stale job, cycle failure
  isolation, GPW catch-up/skips/isolation/all-fail through `run_job`,
  default cycle list matches registry, job registration);
  `tests/test_nbp.py` late-publication catch-up; default job sets updated.
- Docs: roadmap 2.6 checked (Phase 2 complete), architecture module/job
  rows, TODO index.
- Verified: ruff clean; pytest 85 passed.

**Gotchas:** stale thresholds are calendar-day based (holiday calendar
awareness deferred; stale when age > threshold); collected-today is false
on weekends/holidays by design; RSS freshness = last new article insert;
`run_collection_cycle` is an operational replay helper, not scheduled;
briefing-note wiring is Phase 3.8 #35. Review FAIL findings addressed:
NBP date-targeted catch-up, GPW per-date commits (no write lock across
network I/O), cycle default list derived from registry, inner status/no_data
recorded, tests for run_job commit/rollback + midnight rollover.

**Branch state:** `feat/collection-orchestration` → PR #88 (squash);
production still `v0.1.0` (no release tag yet).

**Next:** Phase 2 complete → Batch 2 Phase 3 AI (#28 pre-filter → #29
triage → #30 synthesis → #31 content cache → #35 briefing → #36 Discord
delivery; investor-gated #32 P/L / #33 suggestions). Pending before next
release (#24): DirectAdmin venv `pip install -r requirements.txt`
(xlrd, feedparser, readability-lxml, lxml) + add `MYFUND_API_KEY` to
server `backend/.env` before restart.

## 2026-12-31 — NBP table A FX collector implemented (#14)

**Done:** Phase 2.4 (#14) implemented on `feat/nbp-fx-collector` → PR #87:
- `app/collectors/nbp.py` — `parse_nbp_table` preserves raw `mid` decimal
  tokens via a `parse_float=_RawNumber` marker (no float round-trip; rejects
  strings/zero/multi-table arrays); validates table A / effectiveDate /
  codes / positive decimal mids; duplicate codes rejected. `fetch_nbp_table_a` latest (`tables/A/?format=json`) and dated
  (`tables/A/YYYY-MM-DD/?format=json`, 404 → None no-publication, 400 /
  non-JSON → NbpError); honest UA, HTTPS, gzip via httpx.
  `store_nbp_table` upserts 32 rows `(effectiveDate, CODE, PLN, mid, nbp)`
  idempotently; `collect_nbp_fx` / `collect_nbp_job`.
- `app/scheduler/jobs.py` — `nbp_fx_daily` cron 13:00 Europe/Warsaw
  Mon-Fri + 600s jitter, 3 retries. Default jobs now: gpw_xls_daily,
  rss_fetch, myfund_sync, nbp_fx_daily.
- Tests: `tests/test_nbp.py` (exact decimals, bad payloads, URLs/404
  holiday/no UA spoof, HTTP/non-JSON errors, idempotent upsert, no-data
  partial, job registration); default job sets updated.
- Docs: roadmap 2.4 checked, architecture module/job rows, TODO index.
- Verified: ruff clean; pytest 74 passed; live NBP probe effective
  2026-12-30 (today's table not yet published at 10:28 CET), USD 4.1821 /
  EUR 4.4368, 32 rows stored.

**Gotchas:** NBP `mid` is a JSON number with variable precision and trailing
zeros (e.g. PHP 0.0650) — never round-trip through float; use
`parse_float=str`. `tables/A/` returns the latest published table (not
necessarily today's); date query 404 = holiday/pre-publish (normal), 400 =
bad range; publication time unverified before noon (lower bound 10:28 CET)
→ schedule 13:00 Warsaw. No auth/cookies/UA gate; HTTPS only per NBP notice.
Store all 32 codes as `base=CODE, quote=PLN`, date=effectiveDate (not fetch
date); no PLN/PLN row, no derived cross rates.

**Branch state:** `feat/nbp-fx-collector` → PR #87 (squash); production
still `v0.1.0` (no release tag yet).

**Next:** Batch 1 point 2 — #16 collection orchestration (daily sequence,
collected-today flags, stale-source detection, previous-weekday GPW catch-up);
then Phase 3. Pending before next release (#24): server `pip install -r
requirements.txt` (xlrd, feedparser, readability-lxml, lxml) + add
`MYFUND_API_KEY` to server `backend/.env` before restart.

## 2026-12-30 — myfund REST client merged (#13 closed)

**Done:** close-out of the Phase 2.3 (#13) work implemented earlier this
session (details in the entry below). PR #85 squash-merged to `main` as
`425e77b` (`feat: myfund REST client + own-wallet holdings snapshot sync
(#13) (#85)`); issue #13 closed. Squash content confirmed: `app/collectors/myfund.py`,
`app/scheduler/jobs.py` (+`myfund_sync` cron 18:30 Europe/Warsaw), `app/scheduler/runner.py`,
`tests/test_myfund.py`, docs (`docs/tech/roadmap.md` 2.3 checked,
`docs/tech/architecture.md` rows, TODO index, session log) — 9 files, +812/-18.
Verified on merged `main` this close-out: `pytest -q` → **67 passed**
(1 Starlette/httpx deprecation warning), `ruff check .` → clean. No docs
drift: TODO.md already lists #13 under Closed — foundation.

**Gotchas:** none new. Carried forward from the implementation entry:
`getPortfel.php` wants the exact portfolio **name**, `format=json` is
mandatory, full response needs `status.code == "0"` + a `tickers` key, one
Warsaw-today `as_of` per portfolio sync, `raw_json` holds private holdings
(DB only). Local branch `feat/myfund-rest-client` deleted after merge;
remote branch kept as granular history. Project board status for #13 still
needs a classic PAT (#45) — the issue is closed, the item is not set to Done.

**Branch state:** `main @ 425e77b`, clean, in sync with `origin/main`; no
open work branch (remote `origin/feat/myfund-rest-client` kept). Production
still runs `v0.1.0` (no release tag for the Phase 2 work yet).

**Next:** Phase 2 remaining — #14 NBP FX collector (P2), #16 collection
orchestration (P2), then Phase 3. **Pending user actions before the next
release tag (#24):** `pip install -r requirements.txt` in the DirectAdmin
venv (xlrd, feedparser, readability-lxml, lxml) and add `MYFUND_API_KEY` to
the server `backend/.env`, both before the manual restart.

## 2026-12-30 — myfund REST client + holdings sync implemented (#13)

**Done:** Phase 2.3 (#13) implemented on `feat/myfund-rest-client` → PR #85:
- `app/collectors/myfund.py` — `MyFundClient` (apiKey query param +
  `format=json`; `getPortfele.php` wallet discovery; `getPortfel.php`
  `portfel=<exact name>` full snapshot (requires status.code=="0" and
  `tickers` key) + `scope=portfel` summary; logical `status.code` errors;
  key never in error messages) and `sync_myfund` storing `portfolios` +
  `holdings` snapshots (`tickerClear`, units from `liczbaJednostek`,
  avg_cost from `cenaZakupu`, currency `walutaWaloru`, one `as_of` per
  portfolio sync = Warsaw today; per-ticker `data` stays in `raw_json`, full
  ticker in `raw_json`). Network fetches happen first, then one transaction
  with per-wallet SAVEPOINTs (caller/runner commits; partial/all-failed
  status); snapshots replace per portfolio + sync `as_of` (idempotent).
  `parse_myfund_number` handles `+`, `&nbsp;`, spaces, comma/dot formats;
  error text scrubbed (`_safe_error`) before counts; `collect_myfund_job`
  reads `MYFUND_API_KEY` via `load_settings()`.
- `app/scheduler/jobs.py` — `myfund_sync` cron 18:30 Europe/Warsaw + 300s
  jitter, 3 retries. Default jobs now: gpw_xls_daily, rss_fetch, myfund_sync.
- Tests: `tests/test_myfund.py` (client auth/redaction, hostile numbers,
  idempotent snapshot sync, as_of history, malformed response preserves old
  snapshot, job_runs counts redaction, partial/all-failure, missing-key
  fail-fast, job registration); **67 passed**; ruff clean.
- Review FAIL findings fixed: one `as_of` per portfolio sync (Warsaw today;
  ticker quote dates stay in raw_json); full response requires
  `status.code=="0"` + `tickers` (empty dict allowed) so malformed responses
  preserve snapshots; error text + runner counts scrubbed for `apiKey=` and
  key literal; fetch-first then one transaction/savepoints (no per-wallet
  commit leak); docs corrected (no client cache/owner-only job row);
  multi-tenant wallet schema note added to #63.
- Verified live with local key (temp DB, no data printed): status ok,
  6 wallets, 13 holdings, 0 errors.
- Docs: roadmap 2.3 checked, architecture module/job rows, TODO index,
  #24 pending action updated.

**Gotchas:** `getPortfel.php` requires exact portfolio **name** (key
`portfel`), not numeric wallet id; missing `format=json` returns PHP
var_dump/HTML instead of JSON; `scope=portfel` response has no top-level
`status` (lenient), full requires `status.code == "0"` and a `tickers`
key; `portfel.data` is an HTML entity (`&nbsp;`) — snapshot `as_of` is one
Warsaw-today date per portfolio sync (ticker quote dates are in raw_json).
REST cannot reach public/community portfolios (only own wallets) — #64
stays gated on #46. `raw_json` contains private holdings -> DB only, never
logs/channels. Sync fetches all wallets before opening the write
transaction; caller/runner commits; per-wallet SAVEPOINTs isolate DB
failures. Public/community portfolio sync (8 shortlist) remains blocked.

**Branch state:** `feat/myfund-rest-client` → PR #85 (squash); production
still `v0.1.0` (no release tag yet).

**Next:** #14 NBP FX collector (P2), #16 orchestration (P2), then Phase 3.
**Pending user actions before next release:** `pip install -r
requirements.txt` in DirectAdmin venv (xlrd, feedparser, readability-lxml,
lxml) and add `MYFUND_API_KEY` to server `backend/.env` before restart
(prod `myfund_sync` fails fast without it) — tracked in #24.

## 2026-12-30 — RSS pipeline implemented (#12)

**Done:** Phase 2.2 (#12) implemented on `feat/rss-pipeline` → PR #84
(issue #12 closed):
- `app/collectors/rss.py` — verified default feeds (bankier, parkiet, money,
  strefa, gpw_press, gpw_calendar, comparic, cnbc_top) + supplementary list;
  browser UA (CNBC/Yahoo require it); feedparser on raw bytes + HTML
  rejection; URL normalization (strip utm/tsrc/feed_item_type) + composite
  URL+title hash for GPW calendar; accent-insensitive title similarity dedupe
  (48h window, 0.9 threshold); 14-day freshness filter; per-feed SAVEPOINT
  isolation (partial status, all-failed raises for retries); dynamic Yahoo
  per-ticker feeds from active `yahoo_rss` mappings.
- `app/db/migrations/0003_articles_content.sql` — articles `summary`,
  `content`, `content_status`, `fetched_at` + `collected_at` index.
- Content cache: readability-lxml extraction + money.pl `<article>` fallback;
  blocked domains (bankier/comparic/seekingalpha) skip HTTP -> `feed_only`
  summary; per-article failures isolated; cached by `url_hash`.
- `app/scheduler/jobs.py` — `rss_fetch` interval 60 min + 300s jitter,
  2 retries, wired in default jobs.
- Docs: sources-shortlist rewritten with exact live-verified URLs/nuances
  (bankier `/rss/wiadomosci.xml`, parkiet `/rss_main`, strefa `/rss.xml`,
  plural gpw press, CNBC browser UA, Yahoo `.WA` stale for PL), roadmap 2.2
  checked, architecture rows, TODO index, #24 pending dependency note updated.
- Deps added: `feedparser>=6.0.11`, `readability-lxml>=0.8.1`, `lxml>=5.0`.
- Verification: ruff clean; pytest 56 passed; live run all 8 default feeds:
  235 items, 175 inserted, 6 duplicate_url, 4 duplicate_title, 50 skipped_old,
  5 content extracted (limit). Review FAIL findings fixed before merge:
  savepoint rollback now discards copied title list/counters; title dedupe
  preserves number-variant headlines; block-tag text extraction joins with
  spaces; content cache splits retryable `fetch_error` (attempt cap 3) from
  terminal `feed_only`/`failed`; blocked-domain suffix matching; composite
  feed titles excluded from shared dedupe; exact job-set test restored.

**Gotchas:** CNBC/Yahoo RSS reject library UAs (403/404) -> fixed browser UA
needed for RSS only (GPW archive still uses honest non-browser UA). Bankier
`/rss/` is HTML index, not feed; article pages behind Cloudflare -> feed
excerpt only. GPW kalendarium links are not item-unique -> composite hash
link+title; skip title similarity for such feeds. Strefa/GPW feed windows
contain old items -> freshness filter required. Content fetch limit 50/run;
live probe set 5.

**Branch state:** `feat/rss-pipeline` → PR #84 (squash); production still
`v0.1.0` (no release tag yet).

**Next:** #13 myfund REST client (P1; investor gate), #14 NBP FX (P2),
#16 orchestration (P2), then Phase 3. Before next release tag: `pip install -r
requirements.txt` in DirectAdmin venv (xlrd, feedparser, readability-lxml,
lxml) — #24.

## 2026-12-30 — GPW archive XLS collector implemented (#11)

**Done:** Phase 2.1 (#11) implemented on `feat/gpw-archive-collector`;
merged via PR #83 (issue #11 closed):
- `app/collectors/gpw_xls.py` — daily GPW archive downloader/parser
  (stocks, indices, ETF, bonds): xlrd for legacy BIFF8 `.xls`; raw files
  archived under `data/gpw/<date>/` with sha256 manifest (only cached after
  successful parse; corrupt/mismatched cache dropped and re-fetched);
  HTML no-data response recorded as `no_data` (all-no-data job = `partial`),
  not a failure; plain non-browser UA required; `unmapped_sample` in counts.
- `app/symbols/gpw_archive_seed.json` + `app/symbols/seed.py` — 571-symbol
  verified seed catalog from the 2026-12-29 GPW archive snapshot; seed is
  insert-only for existing symbols (owner-edited `asset_class`/fields/active
  preserved); canonical `CEEPLUS` ticker with exact source `CEEplus`.
- `app/scheduler/jobs.py` — new `default_jobs()` registry (moved out of
  `registry.py`, wired in `app/main.py`): `gpw_xls_daily` cron 18:15
  Europe/Warsaw Mon–Fri, 900s jitter, 3 retries.
- Tests: `tests/test_gpw_xls.py` (new), `tests/test_symbol_registry.py`
  updated. Docs: roadmap 2.1 checked (xlrd-not-openpyxl note),
  `docs/tech/symbol-registry.md` seed-source section, architecture,
  ADR 0006, `docs/planning/sources-shortlist.md`; xlrd added to
  `pyproject.toml` + `requirements.txt`.
- Verified: pytest 45 passed, ruff clean; live 2026-12-29 probe
  rows=571, stored=571, unmapped=0 (PKOBP close 108.84).

**Gotchas:** GPW archive `.xls` files are legacy BIFF8 — openpyxl cannot
read them (the roadmap said openpyxl; corrected to xlrd, which only reads
`.xls`). Browser-like User-Agent gets reset by the GPW server; a plain
non-browser UA is required. Weekends/holidays/pre-publish return HTML
instead of XLS, so that response must map to `no_data` rather than error.
Review findings fixed before merge: seed insert-only preserves owner edits;
raw XLS cached only after successful parse (poisoned cache refetched);
`unmapped_sample` recorded; all-no-data yields `partial`; architecture cron
row updated; seed canonical `CEEPLUS` vs source `CEEplus`. Deliberately not
fixed in #11: catch-up for late/missed days (commented on #16).

**Branch state:** merged to `main` via PR #83 (squash), local branch
deleted, remote branch kept; production still on `v0.1.0` (no release tag
for this phase work yet).

**Next:** Phase 2 remaining: #12 RSS pipeline, #13 myfund REST client,
#14 NBP collector, #16 orchestration. **Pending user action before next
release tag:** `pip install -r requirements.txt` in the DirectAdmin app
virtualenv (adds xlrd) before restarting the app — tracked in #24.

## 2026-12-30 — v0.1.0 live on production

**Done:** Re-ran the failed `v0.1.0` release (run `51333384224`) after fixing
repo secrets. `FTP_HOST` needed to be `h65.seohost.pl` (the malformed value
produced `getaddrinfo ENOTFOUND`); with corrected secrets the deploy uploaded
26 files / 31.3 kB in 27s to
`/home/srv94329/domains/marketmind.tomaszbyczek.pl/backend/` (FTP home = domain
root, `FTP_SERVER_DIR` left unset so the `/backend/` default applies; future
frontend gets its own `/public_html/` deploy step). One-time server bring-up
(user in DirectAdmin): `pip install -r requirements.txt` into
`/home/srv94329/virtualenv/.../backend/3.13` (panel requirements button was
unavailable; installed via terminal), recreated missing `backend/.env`
(`APP_ENV=production`, `APP_DB_PATH=data/marketmind.db`, `SECRET_MASTER_KEY`,
`APP_ADMIN_PASSWORD`), restarted the app. Re-ran only the smoke job: **whole
release pipeline green**. Live: `GET
https://marketmind.tomaszbyczek.pl/backend/health` → 200 `{"status":"ok",
"db":"ok","secrets":"ok","env":"production","version":"v0.1.0"}`. Docs:
deploy.md status + gotchas; roadmap 5.1/5.5 checked; issues #41 (Passenger
packaging) and #48 (TLS + subdomain) closed; TODO index updated.

**Gotchas:** First failed deploy (`ECONNRESET` on data socket) left the FTP
sync state absent / upload landed before the server tree existed; a rerun
with corrected secrets was clean. `backend/.env` was absent at bring-up
(`find` found none under marketmind) - recreated on server, never in git.
DirectAdmin's generated `public_html/backend/.htaccess` is the Passenger
mount (keep it). `HEALTH_URL` is stored under repo **secrets** but workflow
reads `vars.HEALTH_URL` (ignored; default URL is correct — move to Variables
when convenient). Stale stderr.log held the old placeholder recursion
traceback; the real boot error was `No module named 'uvicorn'` until the
venv install. Project board sync still needs a classic PAT (#45).

**Branch state:** `main` after merge of `docs/session-log-2026-12-30`; no open
work branch; production runs `v0.1.0` from `e767d66` tag `v0.1.0`.

**Next:** Phase 5 remaining: #42 CI/CD exit (second end-to-end tag deploy),
#43 rollback drill, #44 monitoring. Phase 2 collectors: #15 scheduler + run
log or #10 symbol registry design (both P1); then #11-#14/#16. Phase 6
Discord: #58 multi-tenant schema (interactions prerequisite #48 now done; TLS
live).

## 2026-12-23 — First release v0.1.0: server setup done, FTP deploy failed (paused)

**Done:** Server setup advanced with user: created/corrected subdomain
`marketmind.tomaszbyczek.pl` (earlier typo `merketmind...` removed; DNSSEC-free
A record `188.210.222.19` now authoritative; local resolver cache lagging),
TLS works; DirectAdmin Python 3.13.18 app started at
`/home/srv94329/domains/marketmind.tomaszbyczek.pl/backend` (URL
`marketmind.tomaszbyczek.pl/backend`), `.env` present with keys `APP_ENV`,
`APP_DB_PATH`, `APP_ADMIN_PASSWORD`, `SECRET_MASTER_KEY`; new FTP account
`marketmindftp@tomaszbyczek.pl` shown in DirectAdmin rooted at
`/home/srv94329/domains/marketmind.tomaszbyczek.pl/`. Repo secrets
`FTP_HOST=h65.seohost.pl`, `FTP_USER`, `FTP_PASS` added by user. User
approved production tag; pushed **`v0.1.0`** on `main @ 8b8d08d` (release
pipeline run 51333384224): gates passed, package + GitHub Release created -
but **deploy job failed** at FTP step (`ECONNRESET` on data socket right
after `CWD /` -> `MKD backend` succeeded, i.e. the action saw a fresh
`backend` instead of the existing app dir); smoke skipped. No code changes
on `main`; session paused here.

**Gotchas:** FTP action log shows it tried to create `/backend` although
`marketmindftp@tomaszbyczek.pl` home already has `backend` - likely the
`FTP_USER` secret is not that account (old NetVisor credentials?) or the
FTP action's root is `public_html`; `public_html/backend/` exists (contents
not yet inspected). Pending diagnostic commands given to user:
`ls -la ~/domains/marketmind.tomaszbyczek.pl/public_html/backend/` and
`find ~ -maxdepth 7 \( -name build_info.json -o -name .ftp-deploy-sync-state.json \) -ls`.
Also `ls -la backend/` shows `stderr.log` (184 KB), `__pycache__`, placeholder
`passenger_wsgi.py` (488 B) still in place - our app tree has NOT landed.
Potential stray `public_html/backend` to remove after locating files. DirectAdmin
subdomain list also still had typo DNS record resolving on old NS cache.

**Branch state:** `main @ 8b8d08d`, clean, synced; tag `v0.1.0` exists on
origin (deploy failed). No open work branch.

**Next:** On return - identify actual FTP landing path/user (check which
`FTP_USER` secret was set, inspect `public_html/backend/`, `find` for
`build_info.json` / `.ftp-deploy-sync-state.json`); fix FTP root or
`FTP_SERVER_DIR`; re-run failed deploy job (or re-trigger pipeline) after
removing stray folder if any; then activate app venv, `pip install -r
requirements.txt`, restart in DirectAdmin, check `/health` returns
`version: v0.1.0`. Then continue Phase 2 collectors / #41 closure. Project
board ops/statuses still pending classic PAT (#45).

## 2026-12-23 — Deploy scaffold: Passenger packaging + tag-driven FTP release (#73)

**Done:** Phase 5.1 (#41) scaffold merged on `main` as `e3ce613` (PR #73,
review gate PASS-WITH-NOTES, findings addressed):
- `passenger_wsgi.py` — embedded-uvicorn WSGI shim per ADR 0006 (free-port
  daemon thread, `/backend` mount-prefix strip via SCRIPT_NAME +
  `MARKETMIND_BASE_PATH`, percent-encoded paths, 411 on unknown-length
  bodies, 503/502 logging, no orphan server on timeout).
- `app/main.py` — `/health` now returns `version` from generated
  `build_info.json` (falls back `dev`).
- `requirements.txt` + `.env.example`; CI (`ci.yml`) and tag-driven
  `release.yml`: gates (tag-on-main check, requirements==pyproject check,
  ruff, pytest) -> package with build_info -> GitHub Release asset ->
  upload-only FTP deploy (`SamKirkland/FTP-Deploy-Action` pinned SHA,
  `FTP_SERVER_DIR` default `/backend/`) -> manual DirectAdmin restart ->
  `/health` smoke requiring the pushed tag's version.
- `docs/tech/deploy.md` setup/release/rollback guide; README deploy pointer;
  `tests/test_passenger_wsgi.py` (16 pytest pass, ruff clean); ADR 0006 and
  roadmap 5.1 local-smoke wording updated (WSGI shim test, not gunicorn).
- Model overrides switched to `opencode-go/deepseek-v4.1-flash` in repo
  `.opencode/agent/reviewer.md` and global `~/.config/opencode/agents/{hq,session-log}.md`
  (reviewer subagent works again). User added repo secrets FTP_HOST/FTP_USER/
  FTP_PASS.

**Gotchas:** reviewer's configured old model `openrouter/z-ai/glm-5.3-flash`
was unavailable — user approved switch to DS V4.1 Flash 1214. Smoke must
match `version` or it could pass against the stale Passenger process.
Dependency changes need manual `pip install -r requirements.txt` in the app
venv after deploy (workflow cannot run pip). Plain FTP kept (NetVisor
precedent); switch to FTPS if SEOHost confirms. CI workflow runs on PR/push
main; first run was queued at close.

**Branch state:** `main` @ `e3ce613`, clean, synced; remote branch kept,
local branch deleted.

**Next:** user server setup in DirectAdmin — create subdomain + DNS/TLS
(#48), Python 3.13 app at `/domains/marketmind.tomaszbyczek.pl/backend`
(URL path `/backend`, startup `passenger_wsgi.py`, entry `application`),
create `/backend/.env` from `.env.example` (SECRET_MASTER_KEY,
APP_ADMIN_PASSWORD), then first tag `v0.1.0` (requires user OK); after deploy
run `pip install -r requirements.txt` in the app venv + restart; smoke checks
`/health` version. Then start Phase 2 collectors (#15 scheduler first or
#10 symbol registry). Board status for #41/#57-#71 still pending classic PAT
(#45).

## 2026-12-23 — Multi-tenant Discord pivot: grilling closed + plan-sync

**Done:** Grilled and settled the multi-tenant Discord pivot, then shipped the
plan-sync on PR #72 (`docs/multi-tenant-discord-pivot`, docs-only, review-gate
exempt). Decisions: invite-only subscribers with owner = subscriber #1 +
owner role, multi-tenant schema from day 1; Discord-only interaction via
slash commands/modals/buttons over HTTP interactions endpoint (deferred 3s
ack; no Gateway socket); fixed bot-provisioned private channel set
(`#assistant`, `#purchased`, `#stocks`, `#etfs`, `#bonds`, `#crypto`
placeholder, `#investors`, `#daily`; global `#howto`, `#requests`; `#watched`
dropped); config agent = triage gate -> proposed diff -> author-only approval
(15-min expiry) -> audit; two-tier source states (approved on-demand vs
default-checked) with shared fetch/cache per URL hash + per-subscriber
filtered views; relevance includes country/global macro news; manual
`/purchase` ledger (wrappers IKE/IKZE/OKI, default taxable regular) until
myfund linked, then obsolete; per-user myfund OAuth primary + modal API-key
fallback encrypted per subscriber; multiple wallets aggregated into
`#purchased`/`#daily`; `#investors` tracks public portfolio snapshot diffs
(gated on #46); no admin panel/login (server env/config file only, ADR 0008
supersedes 0004; ADR 0007 amends 0003); public web = sanitized showcase only;
per-subscriber PL/EN feed language, commands English. Docs updated:
design-tree, roadmap (Phase 4 showcase-only, 4.2 removed, 4.5 re-scoped env
hygiene, Phase 6 added, deferred updated), architecture, AGENTS.md, README,
TODO.md, reviewer wording. GitHub: milestone 8 "Phase 6 - Discord multi-tenant
interface" created (due 2027-04-30); umbrella #57 + sub-issues #58-#67;
deferred backlog #68-#71 under #20; milestones 5/7 descriptions and issues
#17/#18/#20/#21/#36/#37/#50 updated; #38 closed not planned.

**Gotchas:** Chat-like free-text via Gateway websocket/polling abandoned for
slash-command HTTP interactions on shared hosting. Admin panel removed
entirely - config is server env only. Project board (Projects V2) still needs
a classic PAT: #57-#71 not added to board/statuses not set (#45 pending, #54
Done touch-up still pending). `gh issue create --milestone` needs the title,
not number; `gh api -F` links sub-issues by database id. Keep gh issue titles
ASCII (Windows argv mangling).

**Branch state:** `docs/multi-tenant-discord-pivot` pushed; PR #72 pending
squash-merge at entry time (merged after commit - see GitHub); local branch
deleted after merge; remote branch kept.

**Next:** Restore board ops with a classic PAT (#45) - add #57-#71 to board
and set statuses (#54 touch-up too). Then start implementation: Phase 2 #15
scheduler or Phase 6.1 #58 multi-tenant schema; prerequisite user action #48
TLS + subdomain before live Discord interactions endpoint; Discord bot/app
setup on user's PC. Verify myfund OAuth public redirect before 6.6 (#63) and
public portfolio path #46 before 6.7 (#64).

## 2026-12-15 — Issue tree close-out: milestones verified, title pass completed

**Done:** Close-out of the sub-issue expansion and board restructure (details
in the entry below and PRs #49/#51/#55) — final state summarized once here.
Verified live: all 7 milestones dated (Phase 0 2026-12-31, Phase 1 2026-11-30
record, Phase 2 2027-01-31, Phase 3 2027-02-28, Phase 4 2027-03-31, Phase 5
2027-04-15, Deferred undated); board "MarketMind roadmap" final layout is ALL
issues as items with sub-issue rows nested under umbrella rows (earlier
umbrella-only experiment reversed per user feedback; 47 rows at restructure).
Completed the `Phase <n>[.<task>]:` title pass: sub-issues #28–#44 still
carried `P<n>:` prefixes (the earlier pass covered only #1–#21, #48, #50,
#53, #54 despite logging "ALL") — renamed all 17, so the codified "never
`P<n>`" rule now holds repo-wide. Reconciliation fix: closed **#54** (Phase 1
umbrella) as the phase record — TODO.md already listed it Done and all
sub-issues #3–#9 are Done; Phase 1 milestone now 8 closed / 0 open. #45 (PAT
revoke) verified still OPEN — the single human-only blocker; #46–#48 also
open under #24 as expected. TODO.md verified current; no index changes needed.

**Gotchas:** Board could not be re-verified this session — plain `gh` (the
default fine-grained PAT) fails Projects V2 with `user.projectV2` not
accessible, and the classic PAT was not in hand. Follow-up one-shot PAT
touch-up: confirm the #54 board item shows Done (closing the issue does not
update its project status). Standing Windows gotcha confirmed again: keep
ASCII hyphens in any gh argv strings; #54's close comment and all renamed
titles are ASCII-only.

**Branch state:** `main` @ `4fa95d9` at session start, clean, in sync; this
close-out shipped as PR #56 (`docs/close-out-issue-tree`, docs-only,
review-gate exempt), squash-merged to `main`.

**Next:** user revokes the classic PAT (#45) — still pending, NOT confirmed
done. Then Phase 2 build: #10 (symbol registry design) or #15 (scheduler).
One-shot classic PAT touch-up: set the #54 board item to Done.

## 2026-12-15 — Roadmap tasks expanded into sub-issues (NetVisor pattern)

**Done:** Created 21 granular issues from roadmap Phases 3–5 + the user
umbrella, linked as GitHub sub-issues: #17 → #28–#36 (3.1–3.9; #32/#33 carry
the 💰 investor gate, #34 = P3/last), #18 → #37–#40 + existing #21 (4.1–4.5),
#19 → #41–#44 (5.1–5.4; 5.5 TLS/subdomain is user-side → #48 under #24),
#24 → #45–#48 (PAT revoke, myfund subscription, folder rename, TLS).
Umbrella bodies (#17/#18/#19/#24) rewritten to reference sub-issues.
Labels: 3.x enhancement+P1 (3.7 P3), 4.x enhancement+P2, 5.x chore+P1,
umbrella items chore+P2; milestones follow their phase (5.5 → Phase 5).
Consistency follow-up: Phase 2 had standalone issues (#10–#16) but no
umbrella — created **#50** (Collectors umbrella) and linked #10–#16 as its
sub-issues (verified 7/7). Phase 0 stays umbrella-free by design: one open
task (#1); Phase 1 stays unumbrella'd (all 7 closed, board shows Done).
TODO.md index + Operational rules updated with the sub-issue convention.

**Later same day (user-driven restructure):** board policy REVERSED from
umbrella-only to all-issues-nested (user wanted sub-issues IN the project):
re-added #10–#16 and #28–#48 as items (47 rows total). Phase 0/1 umbrellas
created: **#53** (Phase 0, docs+P1; sub-issues #1, #2) and **#54** (Phase 1,
chore+P1; sub-issues #3–#9 closed record). ALL `P<n>` title prefixes
renamed to `Phase <n>[.<task>]:` (#1–#21, #48, #50) — `P` was colliding
with P1/P2/P3 priority labels. GOTCHA: PowerShell/Python subprocess on
Windows mangles em dashes in `gh issue edit --title` args (turned into
U+FFFD) — use ASCII hyphens in issue titles passed through argv; bodies via
UTF-8 `--body-file` are safe.

**Gotchas:** `gh issue create --milestone` does not accept the milestone
number — pass the title (em dash included). Sub-issue linking API:
`POST /repos/{o}/{r}/issues/{n}/sub_issues` with the issue DATABASE id (not
the number). Old issue numbers #26/#27 gaps belong to PRs. GitHub Projects
AUTO-ADDS sub-issues of project items as flat rows — board was re-scoped to
UMBRELLA-ONLY (user choice 2026-12-15): removed #10–#16 and #28–#48 item
rows (plus #21; it lives under #18's sub-issues), added #50; re-delete
verified stable (18→17 rows). Board ops via classic PAT: `gh project
item-delete <number> --owner <login> --id <item-id>` (no `--project-id`
flag). If umbrella expanders show empty (children not project items),
sub-issue progress is still visible on the parent issues.

**Branch state:** docs commit for TODO/session-log sync pending merge; main
otherwise clean and synced.

**Next:** user action #45 (revoke PAT) first; then build work starts at #10
(symbol registry design) or #15 (scheduler) per Phase 2; Phase 3 sub-issues
wait on Phase 2 data flow.

## 2026-12-15 — Final verification sweep; handoff thread closed

**Done:** No new code or docs — this entry closes the thread recorded in the
entry below. After the user's "is all done here?" prompt, everything was
re-verified live: `main` clean and in sync (`7b3206d`), no open PRs (#23 and
#26 both merged), 15 open issues all labeled and matching the TODO.md index
(#1, #10–#21, #24, #25), board "MarketMind roadmap" (users/Byku98/projects/4)
showing 24 items — 15 Todo + 9 Done (8 foundation + #22), consistent with
issue states. User informed the only outstanding action is revoking the
broad-scope classic PAT (#24, first checkbox) — still pending, NOT confirmed
done as of this entry.

**Gotchas:** none new. Standing reminder: the classic PAT that passed through
chat is broad (`admin:org`, `workflow`, …) and lives in the chat log too —
two reasons not to let it linger (tracked in #24).

**Branch state:** `main` @ `7b3206d`, clean, in sync with origin; no open
work branches.

**Next:** Phase 2 build work — #10 (symbol registry design) or #15 (scheduler
and run log) lead. User action: revoke the classic PAT (#24).

## 2026-12-15 — NetVisor workflow alignment CLOSED; roadmap board created

**Done:** Completed the ChatGPT handoff on #22. PR #23 marked ready and
squash-merged as `125bc99` (docs-only, review-gate exempt); local branch
deleted, remote branch kept as granular history; #22 auto-closed.
Labels settled (user-confirmed): #17 `enhancement`+`P1`, #18 `enhancement`+`P2`,
#19 `chore`+`P1`, #20 `enhancement`+`P3`; created missing `chore` and `P3`
labels. Legacy actions mapped: **#24** (User actions pending umbrella: PAT
revocation, myfund public-portfolio subscription + holdings retest, local
folder rename) and **#25** (vision doc rewrite sections 2/5/7/10, docs P3).
BB watchdog verified inert with evidence (comment on #22): bb app
uninstalled, hook disabled, no scheduled tasks / Run keys; stray bb worktree
at `C:\Users\Byczki\.bb\...\worktrees\thr_f8f63ivjmz-1\MarketPulse` removed
and its local branch deleted. **Projects V2 unblocked** via user-provided
classic PAT one-shot through `GH_TOKEN` (fine-grained PATs cannot access
Projects V2 — same NetVisor finding): created "MarketMind roadmap"
(users/Byku98/projects/4), attached all 24 issues, statuses verified twice:
#2–#9 Done, #22 Done, everything else Todo. TODO.md index rewritten to the
final state.

**Gotchas:** the user's classic PAT has very broad scopes (`admin:org`,
`workflow`, …) — revocation pending (tracked in #24). PowerShell `>` redirect
writes UTF-16 — don't pipe gh JSON output through it for Python parsing;
`gh project item-list` JSON carries a flat top-level `status` per item, no
fieldValues digging needed. `gh issue close` failed harmlessly because the
merge auto-closed #22 first.

**Branch state:** `main` in sync with origin, clean, no open work branches.

**Next:** user revokes the classic PAT (#24). Next build work per TODO:
#10 symbol registry design or #15 scheduler (Phase 2). Nothing else pending
from the workflow-alignment thread.

## 2026-12-15 — NetVisor workflow alignment in progress

**Done:** Opened #22 (`docs`, `P1`), set its GitHub issue status to In progress,
and pushed `docs/align-netvisor-workflow` with draft PR #23. Updated the
MarketMind agent, branch, issue, review, and release instructions in AGENTS.md,
the roadmap, design tree, OpenCode agent, Codex agent definition, and TODO
issue index. Backfilled documented type/priority labels on #1, #10–#16, and
#21; issue #22 records remaining legacy actions.
The previously local Codex agent definitions and source-research skill are
included in this branch. Verified 15 pytest tests, ruff, four TOML files, and
`git diff --check`.

**Gotchas:** The active `gh` token is invalid; Git Credential Manager provides
repository access, but its token cannot query GitHub Projects v2. Issue #22's
native status is In progress via REST. Existing phase issues #17–#20 still
need type/priority labels. Disabled the stale
local `.git/hooks/post-commit` BB Tasks trigger by renaming it to
`post-commit.bb-tasks.disabled`; the referenced `bb.cmd` path no longer
exists. The external BB watchdog still needs inspection. No release or deploy
was attempted.

**Branch state:** `docs/align-netvisor-workflow` pushed to origin; review and
merge pending.

**Next:** Locate the classic PAT with Projects access, attach #22 to the
MarketMind project (or establish the project), create issues for the unmapped
legacy actions listed in #22, settle labels on #17–#20, inspect the BB
watchdog, then complete the docs-only merge and session close-out.

## 2026-12-14 — Local Codex configuration

- Added MarketMind Codex role definitions, a bootstrap section in AGENTS.md, and the market-source-research skill. Codex loads both levels of guidance and discovers the skill.
- The MyFund MCP endpoint is configured. It returned HTTP 401 without OAuth. GitHub also rejected the active local PAT with HTTP 401.
- The changes are local and uncommitted on main. No app, issue, release, or deployment work was performed. The desktop project still needs to be added from this folder.

## 2026-11-30 — Phase 1 complete; myfund/Discord/MCP verified live

**Done:**
- User blockers cleared: myfund REST API key (account `Byku_98`) + Discord
  `daily-briefing` webhook — smoke test delivered HTTP 204 to the channel;
  both stored in local `.env` (gitignored; `.gitignore` created BEFORE
  `.env` so it can't leak)
- market-scout verified myfund REST v1 live: paths end `.php`, auth =
  `apiKey` URL query param (NOT header — earlier header probes 404'd);
  `getPortfele.php` wallet discovery (6 own wallets), `getPortfel.php` full
  snapshot 137 KB vs `scope=portfel` triage 785 B, 5-min server cache,
  HTTP 200 even on logical errors (branch on `status.code`), hostile string
  numbers. Public portfolios NOT reachable via REST — only via in-app
  subscription (untested)
- myfund official MCP verified live end-to-end: OAuth discovery chain
  (resource-metadata.php → /.well-known/oauth-authorization-server/mcp),
  Dynamic Client Registration (client_id `oDYe-s93…`, redirect
  `http://127.0.0.1:8765/callback`), PKCE S256, token exchange done via
  tiny local listener (temp helper, not repo code); 14 tools (positions,
  dashboard, prices, disclosures, forum, tax); live read of Tomek - IKZE:
  14 544.15 PLN, profit 2 731.06, TWR 30.89%. MCP also connected to
  OpenCode itself (user signed in via /mcps) — tokens also in `.env`
- Discord verified: GET webhook 200, POST 204
- **Phase 1 COMPLETE**: `docs/tech/architecture.md` (58a2147) + ADRs
  0001–0006 (8a1489f, incl. 0005 migrations = versioned SQL runner, 0006
  async-under-Passenger via embedded uvicorn); repo skeleton (3316ec0,
  910 lines): FastAPI app factory, WAL DB + thread-local connections,
  versioned SQL migration runner with checksum gate, 12-table schema
  (Postgres-migratable, money as TEXT), Fernet secrets layer with persisted
  self-test probe, pydantic-settings config with fail-fast listing ALL
  missing keys, admin auth (itsdangerous cookie 12h TTL, rate-limited
  login), `/health` (DB ping + secrets self-test). 15 tests green + ruff
  clean; real entrypoint boot smoke `/health` 200 ok. Exit criteria met;
  issues #3–#9 + #2 closed
- roadmap 4.5 "Secrets cutover" added (issue #21): migrate `.env` secrets
  into secrets DB at Phase 4; rotation list = myfund key + Discord webhook
  + MCP tokens (all passed through chat)
- README rewritten with real logo (`docs/assets/marketmind-logo.jpg`,
  76266ac) — README naming residue cleared
- Design tree updated: site URL residue fixed, cleared user actions marked,
  myfund verification recorded

**Gotchas:**
- Browser favicon request hit the local OAuth listener and OVERWROTE the
  real callback capture with `{}` — auth code single-use, had to redo
  approval; fixed listener to ignore non-`/callback` paths
- itsdangerous `max_age=0` is racy (integer-second timestamps) — use
  `max_age=-1` in TTL tests
- sqlite3 connections are thread-bound: FastAPI threadpool vs lifespan
  thread → Database now hands out thread-local connections; SecretsService
  takes Database (per-call conn), not a raw conn
- Module-level `app = create_app(...)` broke test imports → PEP 562
  `__getattr__` lazy entrypoint in `app/main.py`
- `self_test()` as pure encrypt/decrypt passes with a WRONG key — must
  decrypt a persisted probe (test caught this)
- Windows: console cp1252 can't print Polish chars → `PYTHONIOENCODING=utf-8`;
  `touch` failed on missing dir; secrets pasted in chat → rotation at 4.5

**Branch state:** main @ f0bd5d2, clean, pushed

**Next:** Phase 2 collectors — proposed order: 2.5 scheduler + run log
first (skeleton for everything), then 2.1 GPW XLS, 2.2 RSS, 2.4 NBP, 2.3
myfund client (spec fully verified; auth via secrets service, key redacted
from logs), 2.0 symbol registry design. User actions: subscribe to ONE
shortlist public portfolio (holdings verification path), glossary pass
(issue #1) P1. OpenCode myfund MCP now available in-session for portfolio
data checks.

## 2026-11-29 (evening) — Roadmap built, GitHub planning migration, repo conventions

**Done:**
- `docs/tech/roadmap.md` created — the plan of record: all phases with
  per-task exit criteria, deferred backlog, tracking rules (a1ccf08, cadd31b);
  design tree "Build order" now points to the roadmap as the plan
- Planning migrated to GitHub: 7 milestones (Phase 0–5 + deferred backlog) +
  20 issues (#1–#20), all open — verified live via `gh` at session close;
  plan-sync rule (roadmap + design tree + TODO in one commit, mirrored to
  milestones/issues) added to AGENTS.md + marketmind agent
- Frontend stack recorded in design tree Q19: TypeScript + Vite + React,
  static export served by LiteSpeed, TradingView Lightweight Charts (804abeb)
- AGENTS.md conventions: minimal high-signal tests — no coverage quotas or
  test bloat (d8552b1); trunk-based branching, protected `main`, tag
  `vX.Y.Z` = release button, rules in roadmap 5.2 (74faf00)
- Ship-on-trunk rule added to marketmind agent scope (f70fb50)
- TODO updated: roadmap item marked done; glossary/ADRs split out as P1
  Phase 1 kickoff (issues #3/#4)

**Gotchas:**
- Hidden `.opencode/` dir again invisible to glob search at close-out —
  read memory files directly by path (recurring)
- Design tree build-order had to be restructured once the roadmap took over
  as plan of record — avoid duplicating plan detail in both files

**Branch state:** main @ f70fb50, clean, pushed (origin = Byku98/MarketMind)

**Next:** Phase 1 kickoff — `docs/tech/architecture.md` + ADRs 0001–0004
(issues #3/#4), then repo skeleton + gates + `/health` (issue #5). User P1
actions still open: Discord server + `daily-briefing` webhook; myfund
account + REST API key (also unblocks issue #13 and holdings verification).
Glossary pass (issue #1) P1; vision-doc rewrite P3.

## 2026-11-29 — Grilling closed, Phase 0 agent scaffold, writing-for-agents pass

**Done:**
- Grilling rounds 4–5 settled the remaining questions (Q2, Q7–Q9, Q12–Q14,
  Q17–Q20, Q22, Q25–Q26, Q28) → **design tree closed 2026-11-29**
  (`docs/planning/design-tree.md`); only Q21 deferred + 2 user actions remain
- Phase 0 scaffold committed (057b20e): agents `.opencode/agent/marketmind.md`,
  `market-scout.md`, `investor.md`; skill
  `.opencode/skills/market-source-research/SKILL.md`; repo conventions
  `AGENTS.md` (identity, hard invariants incl. token economy + Discord-first
  delivery, secrets + deploy conventions); README status pointer
- Naming settled (Q28): tool/repo = **MarketMind**, remote = `Byku98/MarketMind`,
  site = marketmind.tomaszbyczek.pl (this log's title updated accordingly)
- market-scout shortlist locked: `docs/planning/sources-shortlist.md` — 8
  myfund public portfolios (default set) + RSS portals (bankier, parkiet,
  money.pl, strefainwestorow, GPW official, comparic, CNBC, Yahoo per-ticker,
  SA market_currents) + open verification debts
- Writing-for-agents pass (997c411): AGENTS.md identity de-sedimented
  (conflicting site URLs → single Identity block), negation-style rules in
  scout/investor/skill flipped to positive targets, marketmind.md deduplicated
  against AGENTS.md invariants, scout pointed at sources-shortlist.md as the
  settled set
- TODO.md rewritten with round-4/5 settled lists + Phase 0 checkboxes;
  2026-11-27 session's uncommitted scaffold committed and pushed with it

**Gotchas:**
- Agent docs sedimented the same day they were written — conflicting site
  URLs, negation phrasing, duplication vs AGENTS.md invariants; a full
  writing-for-agents pass was needed before any code exists
- Naming churn left residue: README.md still says "MarketPulse" and the local
  folder is `MarketPulse/` while AGENTS.md mandates MarketMind everywhere;
  tracked in TODO
- Hidden `.opencode/` dir is invisible to glob-style file searches — read
  memory files directly by path

**Branch state:** main @ 997c411, clean, pushed (origin = Byku98/MarketMind)

**Next:** user actions first (P1 blockers): Discord server + `daily-briefing`
webhook; myfund account + REST API key (also unblocks holdings verification).
Then Phase 1 repo skeleton (FastAPI + SQLite WAL, secrets table, collector
stubs against the shortlist). P2: glossary + first ADRs (SQLite, token
economy, Discord-first delivery); vision-doc rewrite (sections 2, 5, 7, 10 +
Discord-first delivery).

## 2026-11-27 — Planning: grilled design tree, global session skills, file scaffold

**Done:**
- Grilling rounds 1–3 captured in `docs/planning/design-tree.md`; vision doc
  (from ChatGPT) adopted as baseline
- Facts verified via research: myfund official MCP at `https://myfund.pl/mcp/`
  (OAuth/DCR, read-only, Basic+ subscription) + REST API `myfund.pl/API/v1`
  (API key, beta); OKI = Osobiste Konto Inwestycyjne launching 2027-01-01;
  IKE/IKZE 2026 limits (28 260 / 11 304 / 16 956 JDG); stooq CSV now
  bot-blocked (PoW + API key); GPW archives = free XLS downloads; RSS feeds
  live-verified: bankier.pl, parkiet, money.pl, strefainwestorow
- Inspected `../NetVisor` deployment (one-time permission, used): SEOHost.pl
  shared hosting, Passenger Python app, FTP-only CI deploy, manual DirectAdmin
  restart, SQLite — MarketPulse to follow same principle (pending Q17 yes)
- Global opencode skills created (generalized from NetVisor, project-agnostic):
  `~/.config/opencode/command/session-start.md`, `command/session-log.md`,
  `agents/session-log.md`
- Project scaffold: `.opencode/memory/SESSION_LOG.md` + `TODO.md` (all open
  grill questions with recommendations), `docs/planning/design-tree.md`,
  README fixed (MarketMind → MarketPulse)

**Gotchas:**
- Vision doc assumes VPS + Docker + Postgres + GH-Actions-SSH — contradicts
  shared-hosting reality; doc sections 2/5/7/10 need rewrite once questions close
- myfund "portfele publiczne" = community portfolios, NOT TFI fund-manager holdings

**Branch state:** main @ eaa6687, uncommitted scaffold (intentional)

**Next:** user answers pending grill questions (Q2, Q7–Q9, Q12–Q14, Q17–Q21 —
in `.opencode/memory/TODO.md` with recommendations); then GitLab repo +
permissions setup (Q20/Q21), Phase 0 agent/skill wiring, myfund MCP OAuth connect
