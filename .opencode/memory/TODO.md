# MarketMind — issue index

GitHub Issues owns actionable work. The roadmap holds sequence and exit criteria;
this file lists issue numbers and current state. Historical notes remain in Git
history, the design tree, and the session log. Issue #22 tracks migration of
legacy actions that had no issue number.

## Operational rules

- Start from a labeled GitHub issue. Set its project status to In Progress
  before or when creating a categorized branch. Push the branch at creation;
  review and squash-merge to `main`; delete the local branch after merge.
- A semver tag on `main` triggers deployment once CI/CD exists. Before a tag
  or push that touches production/demo hosting, warn the user and await OK.
  FTP(S) deployment preserves server `data/`, `.env`, and `logs/`; restart
  manually in DirectAdmin and smoke-check `/health`.
- New issues need a type label and `P1`/`P2`/`P3` priority label. Ask the user
  when either is unclear. Human-only steps belong in a User actions pending
  umbrella issue. When work merges, close its issue or set Done and sync the
  project item. Session close-out reconciles this index with GitHub.

## In progress

- [ ] #22 — Align agents and delivery workflow with NetVisor (P1; In progress)

## Open — Phase 0 and Phase 2

- [ ] #1 — Domain glossary (P1; backlog)
- [ ] #15 — Scheduler and run log (P1; backlog)
- [ ] #11 — GPW archive collector (P1; backlog)
- [ ] #12 — RSS pipeline (P1; backlog)
- [ ] #14 — NBP collector (P2; backlog)
- [ ] #13 — myfund REST client (P1; backlog)
- [ ] #10 — Symbol registry design (P1; backlog)
- [ ] #16 — Collection orchestration (P2; backlog)

## Open — later phases

- [ ] #17 — AI intelligence (backlog; metadata to reconcile under #22)
- [ ] #18 — Web surfaces (backlog; metadata to reconcile under #22)
- [ ] #21 — Secrets cutover (P1; backlog)
- [ ] #19 — Ops and deployment (backlog; metadata to reconcile under #22)
- [ ] #20 — Deferred backlog (backlog; metadata to reconcile under #22)

## Closed — foundation

- [x] #2 — myfund account and REST key (Done)
- [x] #3 — Architecture document (Done)
- [x] #4 — ADRs (Done)
- [x] #5 — Repo skeleton, gates, health (Done)
- [x] #6 — Config layer (Done)
- [x] #7 — Secrets layer (Done)
- [x] #8 — DB schema and migrations (Done)
- [x] #9 — Admin auth (Done)
