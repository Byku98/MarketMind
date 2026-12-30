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

## RSS portals — verified live 2026-12-30 (scout report)

Exact URLs (earlier shortlist spellings were approximate: bankier `/rss/` is an
HTML index, parkiet `/rss` and strefa `/rss` are 404, gpw press path is plural):

**Default-checked feeds (`DEFAULT_RSS_FEEDS` in `app/collectors/rss.py`):**
- Bankier: `https://www.bankier.pl/rss/wiadomosci.xml` (43 items; no guid;
  utm links; Cloudflare blocks article pages → feed excerpt only)
- Parkiet: `https://www.parkiet.com/rss_main` (30 items; link guid; paywall
  teaser only → summary/teaser, no full body)
- Money.pl: `https://www.money.pl/rss/` (15 items; numeric guid; CDATA +
  `&nbsp;`; content extractor must prefer `<article>` over readability)
- Strefa Inwestorów: `https://strefainwestorow.pl/rss.xml` (10 items; full
  HTML descriptions; feed contains old items → freshness filter required)
- GPW press releases: `https://www.gpw.pl/rss_komunikaty_prasowe` (50 items;
  official; no guid; weekly-ish cadence)
- GPW calendar: `https://www.gpw.pl/rss-kalendarium-zdarzen` (42 items,
  links/titles not unique → composite hash link+title; day-level midnight
  pubDate; ETF unit-count changes ("Zmiana liczby instrumentów w obrocie") =
  units in circulation, NOT underlying-basket composition)
- Comparic: `https://comparic.pl/feed/` (20 items; WordPress guid; crypto
  noise; Cloudflare blocks article pages → feed excerpt only)
- CNBC top: `https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114`
  (30 items; **browser UA mandatory** else 403; content extractor works)
- Yahoo per-ticker: `https://feeds.finance.yahoo.com/rss/2.0/headline?s=<TICKER>`
  (generated from active `yahoo_rss` symbol mappings; **browser UA mandatory**
  else 404; region/lang optional; US symbols fresh, `.WA` GPW coverage is
  thin/stale → don't rely on Yahoo for PL freshness; links often off-domain)

**Supplementary (verified, not default-checked):**
- `https://www.bankier.pl/rss/gielda.xml` (overlaps wiadomosci ~20%)
- `https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258`
  (CNBC markets — low cadence, stale across holiday week; recheck weekday)
- `https://seekingalpha.com/market_currents.xml` (7 items, headline-only, no
  description, ETF distribution noise; article pages not extractable)
- `https://www.analizy.pl/rss` (low volume/high signal; readability works)
- `https://www.gpw.pl/rss_komunikaty` (GPW company communiqués, 50 items;
  supplements gpw_press; duplicate titles exist)
- English GPW mirrors (`rss-press-releases`, `rss-news`, `rss-communiques`,
  `rss-calendar-of-market-events`, `rss-resolution-management-board`); GPW
  `rss-communiques-indices` is stale since 2019.

**Content fetch verdict (readability-lxml + httpx):** works for analizy,
strefa, CNBC, GPW, parkiet (teaser only), money.pl with `<article>` fallback;
Cloudflare blocks bankier + comparic article pages (feed summary is the
ceiling); SA/Yahoo external links often low-yield → fall back to feed summary.
All feeds parse as strict RSS 2.0; parse raw bytes (declared vs actual
encoding fine today); HTML 200 responses (wrong URLs) must be rejected by
content-type/root-tag validation.

**Skip (❌/low signal):** PAP + biznes.pap.pl (Incapsula), rp.pl (Cloudflare),
pulsinwestora.pl (500), magazynif.pl (DNS-dead), MarketWatch (advice-column
skew), investing.com (10-item cap), seekingalpha /feed.xml (fund-commentary heavy).

## Open verification debts

1. myfund REST API endpoint shapes — needs account + API key (account settings).
2. Holdings composition + risk-coefficient semantics for the 8 portfolios.
3. Re-check ⚠️ portfolios once holdings are visible.
