# AGENTS.md — MarketMind

AI-powered financial market intelligence: collectors (GPW XLS, RSS, myfund REST,
NBP) → token-tiered AI pipeline → per-subscriber briefings delivered to Discord,
plus a sanitized public showcase. Multi-tenant, invite-only Discord app (owner
+ invited subscribers); Discord slash commands are the only subscriber
configuration surface, and there is no admin panel — operator config lives in
the server env/config file. Deploys the NetVisor way (SEOHost shared hosting,
Passenger, FTP-only CI deploy).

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

## Hard invariants (grilling, 2026-11-29; multi-tenant pivot 2026-12-23)

1. **Token economy**: tiered models (cheap triage → strong synthesis),
   rule-based pre-filtering before every LLM call, URL-hash caching, batched
   summarization. A strong model only ever sees pre-filtered, triaged input —
   including the Discord config agent (triage gate first). Fetches are shared
   globally; per-subscriber feeds are filtered views, never duplicate fetches.
2. **Discord-first delivery & interaction**: full details go to
   per-subscriber Discord channels; the public web page carries sanitized
   showcase info only (sources, collected stats, public-portfolio briefings)
   — a LinkedIn-facing showcase. Discord is the only subscriber interaction
   surface (slash commands/modals/buttons); no admin web panel/login.
3. **LLM config is env/config-driven**: provider, baseURL, API key, per-task
   model — all tokens, LLMs, models, MCPs, secrets live in the server
   env/config file (OpenRouter first; ADR 0008).
4. **SQLite (WAL)**, schema written Postgres-migratable, multi-tenant from
   day 1.
5. **Two-tier portfolio model**: long-term (IKE/IKZE/OKI) vs savings (3–12
   months; omitted wrapper = regular taxable purchase); buy/sell suggestions
   and P/L tracking driven by the subscriber's myfund wallet(s) or manual
   ledger until linked. Money logic always passes the `investor` gate.
6. **Shared-hosting reality**: single FastAPI app + in-process APScheduler.
7. **Dynamic market composition**: tracked symbols change over time; the
   system tracks the changes.
8. **Invite-only multi-tenant isolation**: owner = subscriber #1 with owner
   role; per-subscriber data, credentials, and agent profiles stay isolated;
   channels are a fixed bot-provisioned set (users can't add/remove/rename or
   change routing); no secret is accepted in channel text.

## Conventions

- Code, comments, commits, docs: English. With the user: casual English.
- **Grill the user for missing data; don't guess.** When requirements, data,
  or a design choice are ambiguous or missing, ask targeted questions (use
  the `grilling` skill for plans/decisions) and wait for answers instead of
  inventing assumptions. The user explicitly welcomes being grilled.
- **Tests are minimal and high-signal** — every test guards a real failure
  mode: app boot, `/health`, secrets round-trip, migration cleanliness,
  collector failure isolation, briefing-not-silent. The pytest gate stays
  green with the smallest set that proves those paths. Coverage quotas,
  blanket CRUD tests, and tests that only restate what types already prove
  are deleted on sight — a test earns its place by catching something, or
  it doesn't exist.
- Commits: conventional (`feat:`, `fix:`, `docs:`, `chore:`).
- **Branching**: one logical change per short-lived `fix/`, `feat/`, `ux/`,
  `refactor/`, `docs/`, or `chore/` branch. Push the branch to origin when
  created. Squash-merge to protected `main` with a descriptive squash message;
  delete the local branch afterward. Keep the remote branch while review is
  in flight. No direct pushes to `main`. Full rules: roadmap 5.2.
- **Pre-merge review gate:** every squash-merge to `main` (docs-only commits
  exempt) runs the `code-review` skill on the
  branch diff vs merge-base first — dispatched through the per-project
  `reviewer` subagent (the skill is shared methodology, the reviewer is
  per-repo). Findings are addressed or explicitly waived by the user.
  Reviewer duties + gate details: `.opencode/agent/reviewer.md`.
- **Plan sync**: `docs/tech/roadmap.md` is the plan and `docs/planning/design-tree.md`
  holds the decisions. Any scope or plan change updates both and the TODO
  issue index in the same commit, then updates the matching GitHub milestone,
  issue, and project item. Close an issue only when its exit condition passes.
- **Issue-first tracking**: every actionable item has a GitHub issue with a
  type and `P1`/`P2`/`P3` label. If either is unclear, ask the user. Set its
  project status to In Progress before or when starting the branch; set Done
  on merge. TODO.md lists issue numbers and statuses, not task bodies. Human
  actions belong in a User actions pending umbrella issue. Keep binding
  release and deploy rules under TODO.md Operational rules.
- **Shipped-change upkeep**: before calling work done, sync README, diagrams
  and rendered output when structure changes, API contract docs when endpoints
  change, issues and project fields, and session memory. Verify type-check,
  build, and tests personally; report exact commands and counts.
- ADRs in `docs/adr/` (numbered); glossary in `docs/glossary.md` when created.
- Deploys: FTP(S) upload-only — `data/`, `.env`, `logs/` stay untouched on
  the server; manual DirectAdmin restart; smoke check `/health`. Tags on
  `main` trigger releases once CI/CD exists. Before a tag or any push that
  touches production/demo hosting, warn the user and wait for approval.
- Secrets: operator tokens/LLM keys/MCP creds/secrets live in the server
  env/config file only (gitignored, deploy-untouched). Per-subscriber myfund
  credentials are stored encrypted per subscriber (write-only, redacted,
  unlinkable); values never appear in channel text, logs, or API responses.

## Agents & skills

- `marketmind` (**primary**) — the developer agent; builds the tool,
  orchestrates the team below.
- `market-scout` — read-only source researcher running the
  `market-source-research` checklist. Dispatch for every source-reliability
  question: feeds, portfolios, datasets, new providers, tracked-set changes.
- `investor` — 20y-experience investor. Consult before wiring any buy/sell,
  placement, or P/L logic; risk-first pushback is the quality gate. May also
  run directly as the session agent for money-logic work.
- `reviewer` (per-project) — read-only standards and spec review before merge.
- `session-log` (global) — writes the newest-first session entry and TODO
  issue index at session end.


## Codex execution

For Codex, the main session acts as the MarketMind developer and orchestrator
described in `.opencode/agent/marketmind.md`. Read the latest
`.opencode/memory/SESSION_LOG.md` and `.opencode/memory/TODO.md` at session
start. Use the project agents in `.codex/agents/` and the repo skill
`market-source-research` for their specified workflows. This file governs
when older agent notes disagree about branching, issues, or releases.
