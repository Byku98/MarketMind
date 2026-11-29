# MarketPulse — Session Log (newest first)

Format per entry:

```
## <date> — <short theme>
**Done:** files/changes
**Gotchas:** anything that cost time
**Branch state:** branch / clean or dirty
**Next:** entry points for the next session
```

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
