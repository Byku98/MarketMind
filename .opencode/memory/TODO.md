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
- Phase umbrellas carry their granular tasks as GitHub sub-issues (NetVisor
  pattern): work happens on sub-issues; the parent tracks phase progress and
  its sub-issues progress field. Every issue (umbrellas AND sub-issues) is a
  board item; GitHub nests sub-issue rows under their umbrella row.
- Issue titles prefix with `Phase <n>[.<task>]:` — never `P<n>`; the `P`
  prefix is reserved for priority labels (`P1`/`P2`/`P3`).

## In progress

(none)

## Open — Phase 0 and Phase 2

- [ ] #53 — Phase 0 umbrella (docs, P1; tracking) — sub-issues #1, #2
- [ ] #1 — Domain glossary (docs, P1; backlog) — sub of #53
- [ ] #50 — Collectors umbrella (enhancement, P1; backlog) — sub-issues
      #10–#16 (roadmap 2.0–2.6; #13 carries the 💰 investor gate)
- [ ] #10 — Symbol registry design (enhancement, P1; backlog) — sub of #50
- [ ] #11 — GPW archive collector (enhancement, P1; backlog) — sub of #50
- [ ] #12 — RSS pipeline (enhancement, P1; backlog) — sub of #50
- [ ] #13 — myfund REST client (enhancement, P1; backlog) — sub of #50
- [ ] #14 — NBP collector (enhancement, P2; backlog) — sub of #50
- [ ] #15 — Scheduler and run log (enhancement, P1; backlog) — sub of #50
- [ ] #16 — Collection orchestration (enhancement, P2; backlog) — sub of #50

## Open — later phases

- [ ] #17 — AI intelligence (enhancement, P1; backlog) — umbrella; sub-issues
      #28–#36 (roadmap 3.1–3.9; #32/#33 carry the 💰 investor gate)
- [ ] #18 — Web surfaces (enhancement, P2; backlog) — umbrella; sub-issues
      #21, #37–#40 (roadmap 4.1–4.5)
- [ ] #21 — Secrets cutover (enhancement, P1; backlog) — sub-issue of #18
- [ ] #19 — Ops and deployment (chore, P1; backlog) — umbrella; sub-issues
      #41–#44 (roadmap 5.1–5.4; 5.5 is user-side, tracked as #48 under #24)
- [ ] #20 — Deferred backlog (enhancement, P3; backlog)
- [ ] #25 — Vision doc rewrite, sections 2/5/7/10 (docs, P3; backlog)
- [ ] #24 — User actions pending umbrella (chore, P2; tracking issue) —
      sub-issues #45 (PAT revocation), #46 (myfund public-portfolio
      subscription), #47 (local folder rename), #48 (TLS + subdomain, user
      side)

## Closed — foundation

- [x] #54 — Phase 1 umbrella (chore, P1) — record; sub-issues #3–#9 all Done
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
