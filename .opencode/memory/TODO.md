# MarketMind — issue index

GitHub Issues owns actionable work. The roadmap holds sequence and exit
criteria; this file lists issue numbers and current state. Project board:
"MarketMind roadmap" (users/Byku98/projects/4). Multi-tenant Discord pivot
(2026-12-23): ADRs 0007/0008, Phase 6 umbrella #57; planned issues
#58–#67 created, deferred backlog #68–#71 added under #20.

## Operational rules

- Start from a labeled GitHub issue. Set its project status to In Progress
  before or when creating a categorized branch. Push the branch at creation;
  review and squash-merge to `main`; delete the local branch after merge.
- A semver tag on `main` triggers deployment once CI/CD exists. Before a tag
  or push that touches production/demo hosting, warn the user and await OK.
  FTP(S) deployment preserves server `data/`, `.env`, and `logs/`; restart
  manually in DirectAdmin and smoke-check `/health`.
- New issues need a type label and `P1`/`P2`/`P3` priority label. Ask the user
  when either is unclear. Human-only steps belong in the User actions pending
  umbrella issue (#24). When work merges, close its issue or set Done and sync
  the project item. Session close-out reconciles this index with GitHub.
- Fine-grained PATs cannot access GitHub Projects V2; board operations need a
  classic PAT with `repo` + `project` scopes, passed one-shot via `GH_TOKEN`
  and revoked afterward (NetVisor-proven approach). **2026-12-23 board sync
  pending:** issues/milestones created and edited via fine-grained PAT; add
  #57–#71 to the board and set statuses when a classic PAT is available (#45).
  Also set #41/#48 Done on the board once classic PAT is back.
- Phase umbrellas carry their granular tasks as GitHub sub-issues (NetVisor
  pattern): work happens on sub-issues; the parent tracks phase progress and
  its sub-issues progress field. Every issue (umbrellas AND sub-issues) is a
  board item; GitHub nests sub-issue rows under their umbrella row.
- Dependency changes need a manual `pip install -r requirements.txt` in the
  DirectAdmin app virtualenv before restarting the app. **Resolved
  2026-12-31:** Phase 2 deps (`xlrd>=2.0.2`, `feedparser>=6.0.11`,
  `readability-lxml>=0.8.1`, `lxml>=5.0`) installed before the v0.2.0
  release; future dependency changes follow the same rule.
- **Resolved 2026-12-31:** owner `MYFUND_API_KEY` added to server
  `backend/.env` before the v0.2.0 release; `myfund_sync` has its key.
- **Pending user env for prod Phase 3 AI (next session — tracked in #24):**
  add to server `backend/.env`:
  - `LLM_BASE_URL=https://openrouter.ai/api/v1`
  - `LLM_API_KEY=<OpenRouter key>`
  - `LLM_MODEL_TRIAGE=<cheap model slug>`
  - `LLM_MODEL_SYNTH=<strong model slug>`
  - optional: `LLM_MODEL_SUMMARY`, `LLM_PROVIDER`, `LLM_PRICE_INPUT_PER_MTOK`,
    `LLM_PRICE_OUTPUT_PER_MTOK`.
  Without them triage/synthesis fail fast with `LlmNotConfiguredError`
  (prefilter still runs).
- **Pending user env for Discord bot mode (user uses BOT ONLY, no webhook;
  tracked in #24/#36/#58/#59/#60):** add to server `backend/.env`:
  - `DISCORD_BOT_TOKEN=<bot token>`
  - `DISCORD_PUBLIC_KEY=<application public key>`
  - `DISCORD_GUILD_ID=<server ID>`
  - `DISCORD_OWNER_ROLE_ID=<owner role ID>`
  - optional `DISCORD_APPLICATION_ID=<application ID>` for slash-command
    registration.
  Leave `DISCORD_DAILY_BRIEFING_WEBHOOK` and `DISCORD_CHANNEL_ROUTES` EMPTY
  (bot provisioning creates private category + fixed 8 channels per
  subscriber and stores routes in DB automatically).
  Discord Developer Portal prerequisites: bot scope + `applications.commands`;
  bot permissions **Manage Channels, Manage Roles, View Channels, Send
  Messages, Embed Links**; bot role above roles/members it manages; slash
  commands registered; interactions endpoint URL set to
  `https://marketmind.tomaszbyczek.pl/backend/discord/interactions`
  (confirm server base path); then restart app in DirectAdmin and verify
  `/backend/health` + first interaction provisioning. No production release
  tag without explicit user approval.
- Issue titles prefix with `Phase <n>[.<task>]:` — never `P<n>`; the `P`
  prefix is reserved for priority labels (`P1`/`P2`/`P3`).
- No admin panel/admin login (ADR 0008): operator tokens, LLMs, models, MCPs,
  secrets live in the server env/config file only. Subscriber config via
  Discord slash commands; per-subscriber myfund credentials encrypted
  per subscriber, write-only, redact from logs, never in channel text.
- Discord is invite-only: owner = subscriber #1 with owner role; fixed
  bot-provisioned private channel set (`#assistant`, `#purchased`, `#stocks`,
  `#etfs`, `#bonds`, `#crypto` placeholder, `#investors`, `#daily`), global
  `#howto` + `#requests`; users can't create/remove/rename channels or change
  routing. Public web = sanitized showcase only.

## In progress

(none)

## Open — Phase 0 and Phase 2

- [ ] #53 — Phase 0 umbrella (docs, P1; tracking) — sub-issues #1, #2
- [ ] #1 — Domain glossary (docs, P1; backlog) — sub of #53
- [ ] #50 — Collectors umbrella (enhancement, P1; backlog) — sub-issues
      #10–#16 (roadmap 2.0–2.6; #13 carries the 💰 investor gate); done
      2026-12-30: #10 design, #79 registry schema+loader, #15 scheduler+run log,
      #11 GPW archive collector, #12 RSS pipeline, #13 myfund REST client,
      #14 NBP FX collector, #16 collection orchestration
      Phase 2 remaining: none (all sub-issues #10–#16 done)

## Open — Phase 3

- [ ] #17 — AI intelligence (enhancement, P1; backlog) — umbrella; sub-issues
      #28–#36 (roadmap 3.1–3.9; #32/#33 carry the 💰 investor gate); done
      2026-12-31: #28 prefilter, #29 triage, #30 synthesis, #31 content cache,
      #35 briefing composer, #32 P/L engine (investor review recorded;
      snapshot unrealized P/L only, realized deferred to #63/6.6), #33
      suggestion engine (investor review recorded; deterministic
      review-candidate screening only, placement notes, suggestions table),
      #34 bond screening note (investor review recorded; three-state
      first-period note, official+pinned community, `#bonds` un-degraded)
- [ ] #36 — Phase 3.9 Discord delivery (enhancement, P1; code merged, live
      Discord smoke pending Discord env + release) — sub of #17

## Open — Phase 4 (sanitized public showcase only)

- [ ] #18 — Web surfaces umbrella (enhancement, P2; backlog) — sub-issues
      #37, #39, #40, #21
- [ ] #37 — Phase 4.1 Public landing (enhancement, P2) — sub of #18
- [ ] #39 — Phase 4.3 Sanitization tests (enhancement, P2) — sub of #18
- [ ] #40 — Phase 4.4 tsc gate live (enhancement, P2) — sub of #18
- [ ] #21 — Phase 4.5 Secret rotation and env hygiene (enhancement, P1;
      re-scoped per ADR 0008) — sub of #18

## Open — Phase 5 (ops)

- [ ] #19 — Ops and deployment (chore, P1; backlog) — umbrella; sub-issues
      #42 (CI/CD, open), #43 (rollback drill, open), #44 (monitoring, open);
      #41 done/closed 2026-12-30 (live `v0.1.0`, now `v0.2.0`); 5.5 user-side #48 done/closed
      (tracked under #24)

## Open — Phase 6 (Discord multi-tenant interface, pivot 2026-12-23)

- [ ] #57 — Phase 6 umbrella (enhancement, P1; backlog) — sub-issues #58–#67
- [x] #58 — Phase 6.1 Multi-tenant data model + invite-only onboarding
      (enhancement, P1) — done 2026-12-31 migration 0010 + owner guard +
      subscriber provisioning on first interaction
- [x] #59 — Phase 6.2 Discord interaction endpoint + slash-command surface
      (enhancement, P1) — done 2026-12-31 Ed25519 interactions endpoint +
      deferred follow-up + command family + audit + register_commands
- [ ] #60 — Phase 6.3 Per-subscriber channel provisioning + language
      preference (enhancement, P1) — core provisioning/DB owner routes/owner
      language done 2026-12-31; remaining multi-subscriber briefing fan-out
      (composer/briefings still owner-scoped until #63/6.6)
- [ ] #61 — Phase 6.4 Config agent loop — triage, diff proposal, approval,
      audit (enhancement, P1) — sub of #57
- [ ] #62 — Phase 6.5 Source catalog — approved vs default-checked, shared
      fetch cache (enhancement, P1) — sub of #57
- [ ] #63 — Phase 6.6 Purchased ledger, #daily summary, myfund wallet linking
      (enhancement, P1) — sub of #57 (in scope; OAuth primary + modal key
      fallback)
- [ ] #64 — Phase 6.7 #investors public portfolio tracking (enhancement, P2)
      — sub of #57 (gated on #46)
- [ ] #65 — Phase 6.8 #crypto placeholder under construction (enhancement, P3)
      — sub of #57
- [ ] #66 — Phase 6.9 Shared group/overview channels (enhancement, P2; design
      later) — sub of #57
- [ ] #67 — Phase 6.10 Runtime agent model — shared pipeline, subscriber
      profiles, investor gate (enhancement, P1) — sub of #57

## Open — user actions and deferred backlog

- [ ] #24 — User actions pending umbrella (chore, P2; tracking issue) —
      sub-issues #45 (PAT revocation), #46 (myfund public-portfolio
      subscription; gates #64), #47 (local folder rename); #48 (TLS +
      subdomain) done/closed 2026-12-30
- [ ] #20 — Deferred backlog umbrella (enhancement, P3; backlog) —
      sub-issues #68 (paid subscriptions/billing), #69 (per-subscriber
      quotas), #70 (crypto data sourcing), #71 (URL-fetch optimization and
      cost dashboards); plus #25 vision-doc rewrite (docs, P3)

## Closed — foundation

- [x] #79 — Phase 2.0a Symbol registry migration + loader (Done 2026-12-30;
      `0002_symbol_registry.sql`, `app/symbols/`; docs/tech/symbol-registry.md)
- [x] #15 — Phase 2.5 Scheduler + run log (Done 2026-12-30; `app/scheduler/`)
- [x] #11 — Phase 2.1 GPW archive collector (Done 2026-12-30;
      `app/collectors/gpw_xls.py`, xlrd, seed catalog)
- [x] #12 — Phase 2.2 RSS pipeline (Done 2026-12-30;
      `app/collectors/rss.py`, migration 0003, feedparser/readability)
- [x] #13 — Phase 2.3 myfund REST client (Done 2026-12-30;
      `app/collectors/myfund.py`, own-wallet holdings snapshots; public
      portfolios remain gated on #46/#64)
- [x] #14 — Phase 2.4 NBP FX collector (Done 2026-12-31;
      `app/collectors/nbp.py`, `fx_rates` table A, exact mid strings)
- [x] #16 — Phase 2.6 Collection orchestration (Done 2026-12-31;
      `app/collectors/orchestration.py`, stale_source_check, GPW catch-up)
- [x] #28 — Phase 3.1 Pre-filter rules engine (Done 2026-12-31;
      `app/ai/prefilter.py`, migration 0004 verdict audit, prefilter job)
- [x] #29 — Phase 3.2 Triage tier (Done 2026-12-31;
      `app/ai/budget.py` gateway + `app/ai/triage.py`, llm_calls cost log)
- [x] #30 — Phase 3.3 Synthesis tier (Done 2026-12-31;
      `app/ai/synthesis.py`, migration 0005 TTL cache, synthesis job)
- [x] #31 — Phase 3.4 Content cache (Done 2026-12-31;
      `app/ai/content_cache.py`, migration 0006, hit-rate stats)
- [x] #35 — Phase 3.8 Briefing composer (Done 2026-12-31;
      `app/briefing/composer.py`, per-channel briefings + empty reasons)
- [x] #10 — Phase 2.0 Symbol registry design (Done 2026-12-30)
- [x] #41 — Phase 5.1 Passenger packaging (chore, P1) — live `v0.1.0` deployed
      2026-12-30, `/health` green
- [x] #48 — Phase 5.5 TLS + subdomain (chore, P2) — Done 2026-12-30
- [x] #54 — Phase 1 umbrella (chore, P1) — record; sub-issues #3–#9 all Done
- [x] #2 — myfund account and REST key (Done)
- [x] #3 — Architecture document (Done)
- [x] #4 — ADRs (Done)
- [x] #5 — Repo skeleton, gates, health (Done)
- [x] #6 — Config layer (Done)
- [x] #7 — Secrets layer (Done; admin UI entry retired by ADR 0008, secrets
      service retained for per-subscriber myfund creds)
- [x] #8 — DB schema and migrations (Done)
- [x] #9 — Admin auth (Done; retired from product by ADR 0008; removal
      cleanup in Phase 6)

## Closed — workflow and removed

- [x] #22 — Align agents and delivery workflow with NetVisor (Done,
      2026-12-15; PR #23 squash-merged `125bc99`)
- [x] #38 — Phase 4.2 Admin UI (closed not planned 2026-12-23; admin panel
      removed by ADR 0008)
