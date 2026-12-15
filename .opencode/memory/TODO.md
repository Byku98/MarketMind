# MarketMind — TODO

Priority scale: 1 = now, 2 = next, 3 = later.

## Active workflow work

- [ ] #22 — Align agents and delivery workflow with NetVisor (in progress; P1)

## Operational rules

- Start each change from a labeled GitHub issue and set its project status to
  In Progress before or when creating a categorized branch. Push the branch
  at creation; review and squash-merge to `main`; delete the local branch.
- A semver tag on `main` triggers deployment once CI/CD exists. Before a tag
  or push that touches production/demo hosting, warn the user and await OK.
  FTP(S) deployment preserves server `data/`, `.env`, and `logs/`; restart
  manually in DirectAdmin and smoke-check `/health`.
- This file is an issue index. New actionable entries require a GitHub issue
  number and status. Historical entries below predate this rule and need
  reconciliation against the issue tracker before their next status change.

## From NetVisor session (2026-12-03)

- [x] **P2** Wire the mandatory pre-merge code-review gate — DONE 2026-12-03
      (commit f4bd1f8): gate line in `AGENTS.md` Conventions + dedicated
      per-project `reviewer` subagent (`.opencode/agent/reviewer.md`,
      read-only) running the global `code-review` skill on every change
      landing on `main` (branch merge or direct push; docs-only exempt).
      Findings addressed or explicitly waived by the user.


## Open questions (grilling round 5, 2026-11-29)

**None — design tree closed 2026-11-29.** User actions outstanding:
- [x] **P1** User: myfund account + REST API key — DONE 2026-11-30 (key +
      account `Byku_98` in local `.env`, gitignored)
- [x] **P1** User: Discord server + `daily-briefing` webhook — DONE 2026-11-30
      (webhook URL in `.env`; smoke test delivered HTTP 204 to the channel)
- [ ] **P1** Rotate at secrets cutover (roadmap 4.5 / issue #21) — myfund API
      key, Discord webhook, AND myfund MCP tokens (all three passed through
      chat; MCP client_id `oDYe-s93…` is fine to keep)
- [ ] **P2** User: subscribe to ONE of the 8 shortlist public portfolios in
      myfund, then retest `getPortfele.php`/`getPortfel.php` — the only
      sanctioned path to holdings-level verification of the shortlist
      (REST/MCP both exclude other people's accounts otherwise)
- [x] **P1** Env-vars → secrets-DB migration planned: roadmap task 4.5
      "Secrets cutover" (Phase 4, after admin UI exists)

## Settled (2026-11-29 grilling round 5)

- [x] Q26 admin auth: single admin, password in env var, session cookie
- [x] Q28 naming: tool/repo = MarketMind; **site URL = marketmind.tomaszbyczek.pl**
- [x] Admin page also configures the COMPANY WATCHLIST (which companies get
      detailed info fetching, beyond the global market check)
- [x] Scope: buy/sell suggestions driven by the myfund wallet (actual holdings
      + live P/L) + placement suggestions
- [x] Secrets design: encrypted-at-rest DB table, master key from env var,
      admin panel write-only (masked, never viewable), env-var override
- [x] Agent team: `marketmind` (primary developer), `market-scout` (research),
      `investor` (20y money-logic reviewer) — all created 2026-11-29

## Settled (2026-11-29 grilling round 4)

- [x] Q2 personal/no-auth MVP; community layer = Discord post-MVP
- [x] Q7 PL (WIG20/80 + GPW ETFs) + US popular large caps; dynamic composition
- [x] Q8 long-term (IKE/IKZE) vs savings (3–12mo) tiers + placement suggestions
- [x] Q9 myfund REST in-app; public portfolios tracked (others' moves + ours)
- [x] Q12 provider/key/model per task via deployment config; OpenRouter first
- [x] Q13 token economy = hard invariant (tiers, pre-filter, cache, batching)
- [x] Q14 MVP cut incl. admin config page (tokens, spend, tracked sources)
- [x] Q17 NetVisor deploy principle; public page = LinkedIn showcase, no specifics
- [x] Q18 SQLite WAL, Postgres-migratable schema
- [x] Q19 public landing sanitized + Discord-only full details
- [x] Q20 GitHub Byku98/MarketMind, name kept, solo
- [x] Q22 v1 webhook-only; user must create Discord server
- [x] Q25 bonds + macro = community datasets + web macro context, LOW priority

## Phase 0 — ✅ DONE 2026-11-30

- [x] **P1** Curate "GOOD portfolios" shortlist — DONE 2026-11-29 (8-portfolio
      default set in `docs/planning/sources-shortlist.md`; holdings verification
      blocked until myfund API key — needs account + subscription check)
- [x] **P1** Curate reliable PL/US portals — DONE 2026-11-29 (default set in
      `docs/planning/sources-shortlist.md`: +GPW official feeds, comparic.pl,
      CNBC, Yahoo per-ticker, SA market_currents)
- [x] **P1** market-scout agent + market-source-research skill — created 2026-11-29
- [x] **P1** AGENTS.md repo conventions — created 2026-11-29
- [x] **P2** myfund account setup — DONE 2026-11-30 (REST API key + account
      `Byku_98` in local `.env`; holdings verification now unblocked)
- [ ] **P2** Naming residue per Q28 (MarketMind everywhere): README fixed
      2026-11-30 (76266ac, real logo in `docs/assets/`); local folder
      `MarketPulse/` rename when convenient
- [x] **P1** `docs/tech/roadmap.md` expanded to detailed plan (per-task exit
      criteria) + migrated to GitHub: 7 milestones, 20 issues (2026-11-29).
      Sync rule added to AGENTS.md + marketmind agent.

## Phase 1 (DONE 2026-11-30) — see SESSION_LOG for details

- [x] **P1** architecture.md + ADRs 0001–0006 — DONE (58a2147 + 8a1489f)
- [x] **P1** Repo skeleton + gates + /health (issue #5) — DONE (3316ec0)
- [x] **P1** Config layer (issue #6) — DONE (3316ec0)
- [x] **P1** Secrets layer (issue #7) — DONE (3316ec0); real master key +
      admin password generated into local `.env`
- [x] **P1** DB schema + migrations (issue #8) — DONE (3316ec0)
- [x] **P1** Admin auth (issue #9) — DONE (3316ec0)
- [x] **P0** myfund account + REST API key (issue #2) — DONE, verified live

## Next up — Phase 2 (Collectors)

Proposed build order (2026-11-30): **2.5 first** (scheduler + run log =
skeleton for everything), then 2.1 GPW XLS, 2.2 RSS, 2.4 NBP, 2.3 myfund
client, 2.0 symbol registry design last.

- [ ] **P1** 2.5 Scheduler + run log (issue #15) — first per proposed order
- [ ] **P1** 2.1 GPW archive collector (issue #11)
- [ ] **P1** 2.2 RSS pipeline (issue #12)
- [ ] **P2** 2.4 NBP collector (issue #14)
- [ ] **P1** 2.3 myfund REST client (issue #13 — endpoint spec verified, build
      against it; auth via secrets service, key redacted from logs)
- [ ] **P1** 2.0 Symbol registry design (issue #10)
- [ ] **P2** 2.6 Collection orchestration (issue #16)
- [ ] **P2** User: subscribe to ONE shortlist public portfolio → holdings test
- [ ] **P1** Glossary pass (issue #1)
- [ ] **P3** Vision-doc rewrite (sections 2, 5, 7, 10 + Discord-first delivery)

Note: myfund official MCP is connected to OpenCode in-session (user signed
in via /mcps; tokens in `.env`) — usable for portfolio data checks during
Phase 2.

## Deferred

- [ ] Q21 CI pipeline port to GitHub Actions ("we'll see as we go")
- [ ] Discord bot + community channels (post-MVP)
- [ ] Interactive dashboard (post-MVP)
- [ ] OKI live tracking (2027-01-01)
