# AGENTS.md — MarketMind

AI-powered financial market intelligence: collectors (GPW XLS, RSS, myfund REST,
NBP) → token-tiered AI pipeline → daily briefing delivered to Discord, plus a
sanitized public landing page and an admin config page. Personal tool, no
end-user auth. Deploys the NetVisor way (SEOHost shared hosting, Passenger,
FTP-only CI deploy).

## Where the truth lives

- `docs/planning/design-tree.md` — all settled decisions + open questions.
  Read before proposing anything architectural.
- `.opencode/memory/SESSION_LOG.md` (newest-first) and `.opencode/memory/TODO.md`
  — cross-session state. Session-start/session-log commands maintain them.
- Vision doc (user's ChatGPT export) is BASELINE but partially wrong — see
  "Vision-doc revisions owed" in the design tree. Do not implement VPS/Docker/
  Postgres/GitHub-Actions-SSH from it.

## Hard invariants (decided 2026-11-29 grilling)

1. **Token economy**: tiered models (cheap triage → strong synthesis),
   rule-based pre-filtering before any LLM call, URL-hash caching, batched
   summarization. Never call a strong model on raw unfiltered input.
2. **Discord-first delivery**: full details go to Discord channels via webhook.
   The public web page shows ONLY sanitized info (sources, public-portfolio
   briefings) — it is a LinkedIn-facing showcase. No strategy specifics.
3. **LLM config is env/config-driven**: provider, baseURL, API key, and
   per-task model come from deployment configuration. OpenRouter first, but
   never hardcode.
4. **SQLite (WAL), Postgres-migratable schema**: no SQLite-only tricks.
5. **Two-tier portfolio model**: long-term (IKE/IKZE) vs savings (3–12 months);
   buy-placement suggestions are a first-class feature.
6. **Shared-hosting reality**: single FastAPI app + in-process APScheduler.
   No Docker, no separate workers, no background daemons.
7. **Dynamic market composition**: US large-cap set and tracked ETFs change
   over time; the system tracks the changes, not a frozen list.

## Conventions

- Code, comments, commits, docs: English. Talk to the user: casual English.
- Commit style: conventional commits (`feat:`, `fix:`, `docs:`, `chore:`).
- Repo is `Byku98/MarketMind` on GitHub (name kept), solo, `main` protected.
- Naming (settled Q28): tool + repo = **MarketMind**; public site URL =
  marketpulse.tomaszbyczek.pl. Use "MarketMind" everywhere in code/docs.
- ADRs in `docs/adr/` (numbered), glossary in `docs/glossary.md` when created.
- Deploys: FTP(S) upload-only, never touch `data/`, `.env`, `logs/` on the
  server; manual DirectAdmin restart; smoke check `/health`.
- Site URL: marketmind.tomaszbyczek.pl (settled 2026-11-29).
- Secrets: encrypted-at-rest DB table, master key from env var only; admin
  panel is write-only (masked hint, never returns values); env vars override.

## Agents & skills

- `marketmind` (`.opencode/agent/`, **primary**) — the developer agent.
  Select it as the session agent; it builds the tool and orchestrates the
  team below.
- `market-scout` (`.opencode/agent/`) — read-only source researcher; runs the
  `.opencode/skills/market-source-research` checklist. Dispatch it for any
  "is this source reliable" question instead of trusting memory.
- `investor` (`.opencode/agent/`) — 20y-experience investor subagent. Consult
  before wiring any buy/sell, placement, or P/L logic; its risk-first
  pushback is part of the quality gate. May ALSO be selected directly as the
  session agent (instead of `marketmind`) for autonomous/online work on
  money logic — analysis, wallet P/L review, suggestion vetting.
- `session-log` (global) — memory writer, run at session end via `/session-log`.
