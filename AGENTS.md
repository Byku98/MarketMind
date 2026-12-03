# AGENTS.md — MarketMind

AI-powered financial market intelligence: collectors (GPW XLS, RSS, myfund REST,
NBP) → token-tiered AI pipeline → daily briefing delivered to Discord, plus a
sanitized public landing page and an admin config page. Personal tool, no
end-user auth. Deploys the NetVisor way (SEOHost shared hosting, Passenger,
FTP-only CI deploy).

## Where the truth lives

- `docs/planning/design-tree.md` — every settled decision. Read before
  proposing anything architectural.
- `.opencode/memory/SESSION_LOG.md` (newest-first) + `.opencode/memory/TODO.md`
  — cross-session state; the session-start/session-log commands maintain them.
- Vision doc (user's ChatGPT export) is the BASELINE — and predates the hosting
  reality. Where it conflicts with the design tree, the design tree wins
  (tracked under "Vision-doc revisions owed").

## Identity

- Tool + repo = **MarketMind** (`Byku98/MarketMind`, solo, `main` protected).
- Site = marketmind.tomaszbyczek.pl.
- One name everywhere in code and docs.

## Hard invariants (grilling, 2026-11-29)

1. **Token economy**: tiered models (cheap triage → strong synthesis),
   rule-based pre-filtering before every LLM call, URL-hash caching, batched
   summarization. A strong model only ever sees pre-filtered, triaged input.
2. **Discord-first delivery**: full details go to Discord channels via
   webhook; the public web page carries sanitized info only (sources,
   public-portfolio briefings) — a LinkedIn-facing showcase.
3. **LLM config is env/config-driven**: provider, baseURL, API key, per-task
   model all come from deployment configuration (OpenRouter first).
4. **SQLite (WAL)**, schema written Postgres-migratable.
5. **Two-tier portfolio model**: long-term (IKE/IKZE) vs savings (3–12
   months); buy/sell suggestions and P/L tracking driven by the myfund
   wallet.
6. **Shared-hosting reality**: single FastAPI app + in-process APScheduler.
7. **Dynamic market composition**: tracked symbols change over time; the
   system tracks the changes.

## Conventions

- Code, comments, commits, docs: English. With the user: casual English.
- **Tests are minimal and high-signal** — every test guards a real failure
  mode: app boot, `/health`, secrets round-trip, migration cleanliness,
  collector failure isolation, briefing-not-silent. The pytest gate stays
  green with the smallest set that proves those paths. Coverage quotas,
  blanket CRUD tests, and tests that only restate what types already prove
  are deleted on sight — a test earns its place by catching something, or
  it doesn't exist.
- Commits: conventional (`feat:`, `fix:`, `docs:`, `chore:`).
- **Branching**: trunk-based — `main` only, protected (no force-push/deletion),
  direct push allowed (solo); short-lived `feat/`/`fix/` branches for risky
  work; tags `vX.Y.Z` on `main` = release button. Full rules: roadmap 5.2.
- **Pre-merge review gate:** every change landing on `main` (branch merge or
  direct push, docs-only commits exempt) runs the `code-review` skill on the
  branch diff vs merge-base first — dispatched through the per-project
  `reviewer` subagent (the skill is shared methodology, the reviewer is
  per-repo). Findings are addressed or explicitly waived by the user.
  Reviewer duties + gate details: `.opencode/agent/reviewer.md`.
- **Plan sync**: `docs/tech/roadmap.md` is the plan and `docs/planning/design-tree.md`
  holds the decisions. Any scope or plan change updates roadmap + design tree +
  TODO.md in the same commit, and is mirrored to GitHub milestones/issues
  (milestone per phase, issue per task; close an issue only when its exit
  condition passes).
- ADRs in `docs/adr/` (numbered); glossary in `docs/glossary.md` when created.
- Deploys: FTP(S) upload-only — `data/`, `.env`, `logs/` stay untouched on
  the server; manual DirectAdmin restart; smoke check `/health`.
- Secrets: encrypted-at-rest DB table, master key from env var only; admin
  panel is write-only (masked hint, values never returned); env vars override.

## Agents & skills

- `marketmind` (**primary**) — the developer agent; builds the tool,
  orchestrates the team below.
- `market-scout` — read-only source researcher running the
  `market-source-research` checklist. Dispatch for every source-reliability
  question: feeds, portfolios, datasets, new providers, tracked-set changes.
- `investor` — 20y-experience investor. Consult before wiring any buy/sell,
  placement, or P/L logic; risk-first pushback is the quality gate. May also
  run directly as the session agent for money-logic work.
- `session-log` (global) — memory writer; run `/session-log` at session end.
- **BB Tasks sync (session-close step):** after TODO.md is updated, reconcile
  the bb Tasks kanban (tracker project `MM`) with it — list
  (`bb tasks list --project MM --json`), create tasks for new open items
  (P1→high, P2→medium, P3→low; label feat/docs/infra/user-step; `todo` vs
  `backlog` per phase), mark done/removed items `done`/`canceled` with one
  evidence comment each, fix status/priority drift. The TODO.md file stays
  the source of truth; the kanban is its projection. A `*/5 * * * *` watchdog
  automation (auto_fnhy4ijgue4) covers edits made outside sessions, and the
  repo's local post-commit hook triggers the same watchdog on TODO.md commits.
