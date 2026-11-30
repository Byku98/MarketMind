# 0002 — Token economy as a hard invariant

## Status

Accepted, 2026-11-30

## Context

The product runs an AI pipeline over daily news and market data, forever, at
personal-tool scale. At daily frequency, the cost difference between sending
every raw article to a strong model and sending a pre-filtered, triaged subset
is the difference between cents and dollars per day — indefinitely. The design
tree (Q13) and AGENTS.md hard invariant #1 already settle the principle; this
ADR pins how it is enforced so later phases cannot erode it quietly.

## Decision

Every LLM call satisfies all four properties, enforced in code:

1. **Rule-based pre-filtering** — a config-driven rules engine (recency,
   keyword/source weight, symbol relevance, dedupe) shrinks the raw article
   set before any model call; roadmap task 3.1. Every article carries a
   rule-verdict row, making the economy auditable.
2. **Tiered routing** — cheap triage model vs strong synthesis model; the
   model per task comes from config (env/config-driven, OpenRouter first —
   AGENTS.md invariant #3). A strong model only ever sees pre-filtered,
   triaged input.
3. **URL-hash caching** — content that repeats is never re-summarized;
   cache keyed by URL hash, hit-rate visible in the admin (task 3.4).
4. **Batching** — summarization packs N articles per call instead of one
   call per article.

**Enforcement mechanism:** the AI pipeline stages can only obtain a model
client through the token-budget layer. There is no code path that constructs
an LLM client directly. Tests assert that no unfiltered raw article set ever
reaches a strong model (roadmap Phase 3 exit criterion).

## Consequences

- One chokepoint (the token-budget layer) — a place to log per-call cost
  (into `llm_calls` per task 3.2) and to add budget guards later.
- Slight rigidity: adding a new LLM touchpoint requires wiring it through
  the layer. That friction is the point.
- Cache invalidation is content-driven (hash + TTL), so prompt-template
  changes must include a cache-namespace bump to avoid serving stale
  outputs.
- Cost per briefing is measurable from day one (Phase 3 exit criterion).

## Rejected alternatives

- **Single strong model over raw feeds** — cost explodes at daily scale with
  zero headroom for growth; also wastes strong-model quality on articles the
  rules engine can discard for free.
- **Caching only at the HTTP layer** — misses dedupe by content hash; the
  same story syndicated across portals would be summarized repeatedly.
- **Convention-only enforcement (docs, review discipline)** — invariants
  enforced by review erode; the client-through-budget-layer rule makes the
  violation structurally impossible rather than discouraged.
