# 0003 — Discord-first delivery with sanitized-by-design public API

## Status

Accepted, 2026-11-30. Amended by ADR 0007 (2026-12-23): delivery becomes
Discord-interactive per-subscriber channels; the sanitized public read-model
guarantee is unchanged.

## Context

The vision doc assumed a web dashboard as the core delivery channel. Two
realities reversed that: (1) the user already lives in Discord and wants
briefings pushed, not pulled; (2) the public site (marketmind.tomaszbyczek.pl)
is deliberately a LinkedIn-facing showcase — it must be safe to show a
recruiter, which means it can never expose holdings, P/L, strategy, or
internal config. AGENTS.md invariant #2 and design-tree Q18/Q22 settle the
split; this ADR records how sanitization is guaranteed, not merely intended.

## Decision

**Delivery:** full intelligence — daily briefings, charts, company and
portfolio analysis, P/L, buy/sell suggestions — goes to Discord channels via
webhook only (v1: plain webhooks into a server the user creates; bot and
community channels are post-MVP).

**Public web surface:** sanitized showcase — sources in use, capability
highlights, briefings derived from tracked **public** myfund portfolios only.

**Sanitization mechanism:** enforced by **endpoint design**. Public API
routes are backed by separate read models that physically have no access path
to strategy/holdings data — the public query layer cannot select what it must
not serve. There is no filter-at-the-template step, no flag like
`sanitize=True` on a shared serializer.

**Verification:** automated tests (roadmap 4.3) assert every public endpoint
response is free of holdings, suggestions, P/L, and internal config.

## Consequences

- Two read models instead of one: the public one is tiny and auditable; the
  cost is a little duplication that buys a structural guarantee.
- The guarantee is provable by test (a public endpoint either maps to a
  sanitized read model or the test suite fails), which satisfies the
  "public API provably serves zero strategy specifics" exit criterion.
- Discord webhook is a delivery dependency: briefings fail visibly if the
  webhook dies; delivery failures alert to the same channel (roadmap 3.9),
  and monitoring adds a briefing-silence alert (5.4).
- Public briefings derive from public portfolios only — mirroring the user's
  own wallet details is out of scope for the web forever.

## Rejected alternatives

- **Web dashboard as the primary channel** — the vision doc's assumption,
  reversed: wrong interaction model for the user (push vs pull) and it makes
  the showcase surface indistinguishable from the intelligence surface.
- **Template-level sanitization** (filter fields when rendering) — one
  template slip, one new endpoint, or one serializer refactor leaks
  everything; sanitization-by-filter is intent, not guarantee.
- **Auth gate on the full dashboard** — adds user-management burden to a
  personal tool and still leaves the public page with nothing to show;
  Discord already provides authenticated, channel-scoped access.
