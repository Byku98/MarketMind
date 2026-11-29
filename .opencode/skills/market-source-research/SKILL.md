---
name: market-source-research
description: >
  Verification checklist for MarketMind market data sources — RSS portals,
  myfund public portfolios, community bond datasets. Use when onboarding a new
  source into the collectors or auditing the tracked set.
---

# Market source research — verification checklist

Every source enters the tracked set only after passing these checks. Record
evidence in the report; a verdict without evidence is a guess.

## RSS / news portal

1. **Liveness** — fetch the feed now: HTTP 200, valid XML, ≥5 items.
2. **Freshness** — newest `pubDate` < 48h old (daily publications otherwise ⚠️).
3. **Coverage** — does it match the collector role (PL: GPW/macro; US: mega-cap
   tech, ETF/index news)? Sample 10 headlines.
4. **Bot-resistance** — plain HTTP GET must work without JS/PoW. stooq-style
   PoW challenges or 403s = ❌ for collectors.
5. **Dedupe risk** — cross-check overlap with already-tracked feeds (same wire
   stories republished). Note overlap % estimate.
6. **ToS sanity** — no sign-in-walled feeds, no obvious scraping prohibition.

## myfund public portfolio

1. **History** — ≥2 years of verifiable track record.
2. **Activity** — rebalances/trades within the last 3 months (dead portfolio = ⚠️).
3. **Holdings transparency** — current holdings visible, snapshot date recent.
4. **Risk shape** — no 100% single-leveraged-ETF bets; drawdown behavior sane
   for the claimed style.
5. **Diversification value** — adds a style not already covered by the
   shortlist (PL equities, global ETF, bonds-heavy, etc.).
6. Target: locked-in default set of 5–10 covering distinct styles.

## Community bond dataset (GitHub)

1. Pinned commit/URL — dataset must be version-locked, not a moving branch.
2. Last commit < 12 months, or dataset explicitly frozen-complete (maturity
   calendars are static — that's fine; prices are not).
3. License permits read-only use with attribution.

## Verdict rules

- ✅ live-checked, fits collector role
- ⚠️ usable with stated caveats
- ❌ dead, blocked, off-topic, or unverifiable — say why

Flag unverifiable items as gaps; a ✅ verdict requires a live check — evidence
or it didn't happen.
