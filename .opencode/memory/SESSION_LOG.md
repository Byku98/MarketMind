# MarketMind — Session Log (newest first)

Format per entry:

```
## <date> — <short theme>
**Done:** files/changes
**Gotchas:** anything that cost time
**Branch state:** branch / clean or dirty
**Next:** entry points for the next session
```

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
