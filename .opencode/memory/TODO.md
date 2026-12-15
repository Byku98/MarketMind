# MarketMind — issue index

GitHub Issues owns actionable work. The roadmap holds sequence and exit
criteria; this file lists issue numbers and current state. Project board:
"MarketMind roadmap" (users/Byku98/projects/4). Workflow alignment (#22)
closed 2026-12-15; legacy actions mapped to #24 and #25.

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
  and revoked afterward (NetVisor-proven approach).

## In progress

(none)

## Open — Phase 0 and Phase 2

- [ ] #1 — Domain glossary (docs, P1; backlog)
- [ ] #15 — Scheduler and run log (enhancement, P1; backlog)
- [ ] #11 — GPW archive collector (enhancement, P1; backlog)
- [ ] #12 — RSS pipeline (enhancement, P1; backlog)
- [ ] #14 — NBP collector (enhancement, P2; backlog)
- [ ] #13 — myfund REST client (enhancement, P1; backlog)
- [ ] #10 — Symbol registry design (enhancement, P1; backlog)
- [ ] #16 — Collection orchestration (enhancement, P2; backlog)

## Open — later phases

- [ ] #17 — AI intelligence (enhancement, P1; backlog)
- [ ] #18 — Web surfaces (enhancement, P2; backlog)
- [ ] #21 — Secrets cutover (enhancement, P1; backlog)
- [ ] #19 — Ops and deployment (chore, P1; backlog)
- [ ] #20 — Deferred backlog (enhancement, P3; backlog)
- [ ] #25 — Vision doc rewrite, sections 2/5/7/10 (docs, P3; backlog)
- [ ] #24 — User actions pending umbrella (chore, P2; tracking issue —
      PAT revocation, myfund public-portfolio subscription, local folder
      rename)

## Closed — foundation

- [x] #2 — myfund account and REST key (Done)
- [x] #3 — Architecture document (Done)
- [x] #4 — ADRs (Done)
- [x] #5 — Repo skeleton, gates, health (Done)
- [x] #6 — Config layer (Done)
- [x] #7 — Secrets layer (Done)
- [x] #8 — DB schema and migrations (Done)
- [x] #9 — Admin auth (Done)

## Closed — workflow

- [x] #22 — Align agents and delivery workflow with NetVisor (Done,
      2026-12-15; PR #23 squash-merged `125bc99`)
