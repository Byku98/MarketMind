# MarketMind — Source Shortlist (researched 2026-11-29)

Produced by the `market-scout` agent; every ✅ was live-checked that day.
Full evidence tables in the session log of 2026-11-29; this file is the
working default set for collectors.

## myfund public portfolios — proposed locked-in default set (8)

Holdings-level verification **blocked until REST API key exists** — detail
pages are reCAPTCHA-gated for anonymous visitors; list-page metrics were
live-checked. REST API endpoint shapes also unverified (docs JS-rendered).

| portfolio (user / name / pid) | verdict | style role |
|---|---|---|
| inwest214 / Portfel Zawód Inwestor / 99249 | ✅ | PL equities, stock-picking, community bellwether (1890 watchers, 35.1%/yr) |
| remi@portalanaliz.pl / FIPA / 34601 | ✅ | PL equities, editor-run, ~6.9y record, 25.8%/yr |
| inwestomat.eu / Dywidendowi Arystokraci / 42343 | ✅ | PL dividend/quality, 25.6%/yr |
| MojeIKE / MojeIKE / 30466 | ✅ | Long-term IKE-wrapper mirror, 18.7%/yr |
| elendix / Comeback Kid / 35392 | ✅ | Turnaround/defensive tilt, 34.1%/yr |
| Andy303 / AI WORLD AW / 313950 | ⚠️ | Tech/AI-heavy — style inferred from name, only 5 watchers |
| 7K77 / Obligacje / 41211 | ⚠️ | Bonds-heavy — style inferred from name, 0 watchers |
| marjanosek / Pasywny 1000 / 154546 | ⚠️ | Passive/low-risk, 821d history (just clears 2y) |

Drop/replant the three ⚠️ entries if the API shows holdings contradicting the
claimed style.

## RSS portals — default tracked set

Already tracked (verified 2026-11-27): bankier.pl, parkiet.com, money.pl,
strefainwestorow.pl. Known-bad: stockwatch.pl (no feed, bot-blocks).

**Add (scout verdict ✅):**
- `gpw.pl/rss_komunikaty_prasowe` — official exchange announcements, zero dedupe overlap
- `gpw.pl/rss-kalendarium-zdarzen` — market events + ETF unit-count changes
  ("Zmiana liczby instrumentów w obrocie" — units in circulation, NOT
  underlying-basket composition; corrected by scout 2026-12-30) — feeds the
  dynamic-composition invariant
- `comparic.pl/feed/` — PL macro/FX/rates gap-filler (filter crypto noise)
- CNBC `id/100003114` (top) + `id/20910258` (markets) — US mega-cap/index/Fed/CPI
- Yahoo per-ticker feeds `feeds.finance.yahoo.com/rss/2.0/headline?s=<TICKER>` —
  generated per tracked symbol → fits dynamic composition invariant
- Seeking Alpha `market_currents.xml` — US breaking briefs

**Supplementary (⚠️):** gpw.pl spółek RSS feeds (~2wk stale), analizy.pl /rss
(low volume, high signal — funds/OKI/macro).

**Skip (❌/low signal):** PAP + biznes.pap.pl (Incapsula), rp.pl (Cloudflare),
pulsinwestora.pl (500), magazynif.pl (DNS-dead), MarketWatch (advice-column
skew), investing.com (10-item cap), seekingalpha /feed.xml (fund-commentary heavy).

## Open verification debts

1. myfund REST API endpoint shapes — needs account + API key (account settings).
2. Holdings composition + risk-coefficient semantics for the 8 portfolios.
3. Re-check ⚠️ portfolios once holdings are visible.
