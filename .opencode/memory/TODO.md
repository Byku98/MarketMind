# MarketMind — TODO

Priority scale: 1 = now, 2 = next, 3 = later.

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

## Phase 0 (in progress)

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
- [ ] **P2** Naming residue per Q28 (MarketMind everywhere): README.md still
      says "MarketPulse"; local folder `MarketPulse/` rename when convenient
- [x] **P1** `docs/tech/roadmap.md` expanded to detailed plan (per-task exit
      criteria) + migrated to GitHub: 7 milestones, 20 issues (2026-11-29).
      Sync rule added to AGENTS.md + marketmind agent.
- [x] **P1** `docs/tech/architecture.md` + ADRs — DONE 2026-11-30
      (58a2147 + 8a1489f; six ADRs 0001–0006; issues #3/#4 closed)
- [ ] **P3** Vision-doc rewrite (sections 2, 5, 7, 10 + Discord-first delivery)

## Deferred

- [ ] Q21 CI pipeline port to GitHub Actions ("we'll see as we go")
- [ ] Discord bot + community channels (post-MVP)
- [ ] Interactive dashboard (post-MVP)
- [ ] OKI live tracking (2027-01-01)
