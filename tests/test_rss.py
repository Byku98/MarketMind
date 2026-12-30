"""RSS pipeline guards (Phase 2.2, #12): parsing/cleanup, URL+title dedupe,
published_vs_collected, per-feed isolation, content extraction cache, Yahoo
per-ticker feeds, UA/HTML rejection, default job."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import pytest

from app.collectors import rss
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger
from app.symbols.registry import upsert_mapping, upsert_symbol


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "rss.db")
    apply_migrations(conn)
    return conn


def _feed(items: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel><title>T</title>'
        "<link>https://example.test</link><description>D</description>"
        f"{items}</channel></rss>"
    ).encode()


def _item(title: str, link: str, pub_date: datetime | None, desc: str = "") -> str:
    date_xml = f"<pubDate>{format_datetime(pub_date)}</pubDate>" if pub_date else ""
    desc_xml = f"<description><![CDATA[{desc}]]></description>" if desc else ""
    return f"<item><title>{title}</title><link>{link}</link>{date_xml}{desc_xml}</item>"


def test_parse_rss_cleans_items_and_parses_pubdate():
    xml = _feed(
        "<item><title>WIG20 rośnie &amp;amp; spada</title>"
        "<link>https://www.Example.com/a?utm_source=rss&amp;b=2&amp;a=1</link>"
        "<pubDate>Wed, 30 Dec 2026 16:06:46 +0100</pubDate>"
        "<description><![CDATA[<p>Hello &amp;nbsp; world</p><script>x</script>]]></description></item>"
        "<item><title>No date</title>"
        "<link>https://example.com/b?tsrc=rss&amp;feed_item_type=1</link>"
        "<description>plain text</description></item>"
    )

    items = rss.parse_rss(xml)

    assert len(items) == 2
    first = items[0]
    assert "WIG20" in first.title
    assert first.normalized_url == "https://www.example.com/a?a=1&b=2"
    assert first.published_at == "2026-12-30T15:06:46+00:00"
    assert first.summary == "Hello world"
    assert items[1].published_at is None
    assert items[1].normalized_url == "https://example.com/b"
    with pytest.raises(rss.RssFeedFormatError):
        rss.parse_rss(b"<html><body>not a feed</body></html>")


def test_normalize_title_handles_polish_diacritics():
    assert rss.normalize_title("Zyskuje na giełdzie: Łódź — 5%!") == (
        "zyskuje na gieldzie lodz 5"
    )
    assert rss.clean_text("<p>Hello</p><p>World</p>") == "Hello World"
    assert rss.clean_text("<div>One</div><div>Two &amp;nbsp; three</div>") == (
        "One Two three"
    )
    # number-only headline updates are distinct articles
    existing = [rss.normalize_title("Inflacja w Polsce wynosi 3,4 proc. rdr")]
    assert not rss._similar_title(
        rss.normalize_title("Inflacja w Polsce wynosi 3,8 proc. rdr"), existing
    )
    existing = [rss.normalize_title("WIG20 rośnie o 2 proc.")]
    assert not rss._similar_title(rss.normalize_title("WIG20 rośnie o 3 proc."), existing)
    assert rss._similar_title(
        rss.normalize_title("WIG20 rośnie o 2 proc."), existing
    )


def test_fetch_feed_bytes_uses_browser_ua_and_rejects_html_and_errors():
    seen: list[dict[str, str]] = []

    def ok_handler(request):
        seen.append(dict(request.headers))
        return rss_response(_feed(""), ctype="application/rss+xml; charset=utf-8")

    client = rss.httpx.Client(transport=rss.httpx.MockTransport(ok_handler))
    try:
        assert rss.fetch_feed_bytes("https://example.test/rss", client=client)
    finally:
        client.close()
    assert "Chrome" in seen[0]["user-agent"]

    html_client = rss.httpx.Client(
        transport=rss.httpx.MockTransport(
            lambda request: rss_response(b"<!DOCTYPE html><html>x</html>", ctype="text/html")
        )
    )
    try:
        with pytest.raises(rss.RssFeedFormatError, match="HTML"):
            rss.fetch_feed_bytes("https://example.test/rss", client=html_client)
    finally:
        html_client.close()

    err_client = rss.httpx.Client(
        transport=rss.httpx.MockTransport(lambda request: rss_response(b"x", status=503))
    )
    try:
        with pytest.raises(rss.RssError, match="HTTP 503"):
            rss.fetch_feed_bytes("https://example.test/rss", client=err_client)
    finally:
        err_client.close()


def rss_response(content: bytes, status: int = 200, ctype: str = "application/rss+xml"):
    import httpx

    return httpx.Response(status, content=content, headers={"content-type": ctype})


def test_collect_dedupes_isolates_sources_and_caches_content(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
        fresh = now - timedelta(hours=1)
        feeds = (
            rss.FeedSource("feed_a", "https://feed-a.test/rss"),
            rss.FeedSource("feed_b", "https://feed-b.test/rss"),
            rss.FeedSource(
                "feed_cal", "https://feed-cal.test/rss", hash_with_title=True
            ),
            rss.FeedSource("broken", "https://broken.test/rss"),
        )
        feed_a_xml = _feed(
            _item(
                "PKO Bank Polski zyskuje na giełdzie w Warszawie",
                "https://www.bankier.pl/artykul/1?utm_source=rss",
                fresh,
                "<p>Summary A</p>",
            )
            + _item(
                "Stary artykuł",
                "https://example.com/old",
                now - timedelta(days=30),
                "old",
            )
            + _item("GPW komunikat", "https://example.com/news1", fresh, "Summary 1")
        )
        feed_b_xml = _feed(
            _item(
                "PKO Bank Polski zyskuje na giełdzie w Warszawie",
                "https://www.bankier.pl/artykul/1",
                fresh,
            )
            + _item(
                "PKO Bank Polski zyskuje na gieldzie w Warszawie!",
                "https://example.com/dup-title",
                fresh,
            )
            + _item("Nowy artykuł o obligacjach", "https://example.com/news2", fresh)
        )
        cal_link = "https://www.gpw.pl/kalendarium?date=2026-12-30"
        cal_xml = _feed(
            _item("Wydarzenie A", cal_link, now - timedelta(hours=3))
            + _item("Wydarzenie B", cal_link, now - timedelta(hours=3))
        )
        payloads = {
            "https://feed-a.test/rss": feed_a_xml,
            "https://feed-b.test/rss": feed_b_xml,
            "https://feed-cal.test/rss": cal_xml,
        }

        def fetcher(url, client=None):
            if url not in payloads:
                raise rss.RssError("HTTP 503 boom")
            return payloads[url]

        content_calls: list[str] = []
        body = "<article>" + "<p>" + ("long article text " * 40) + "</p></article>"

        def content_fetcher(url, client=None):
            content_calls.append(url)
            return f"<html><body>{body}</body></html>"

        outcome = rss.collect_rss_feeds(
            conn,
            feeds=feeds,
            include_yahoo=False,
            fetcher=fetcher,
            content_fetcher=content_fetcher,
            now=now,
        )
        conn.commit()

        assert outcome.status == "partial"
        assert outcome.counts["feeds"]["broken"]["error"] == "RssError: HTTP 503 boom"
        assert outcome.counts["totals"] == {
            "items": 8,
            "inserted": 5,
            "duplicate_url": 1,
            "duplicate_title": 1,
            "skipped_old": 1,
        }
        assert outcome.counts["content"] == {
            "extracted": 4,
            "feed_only": 1,
            "fetch_error": 0,
            "failed": 0,
        }
        assert "https://www.bankier.pl/artykul/1?utm_source=rss" not in content_calls

        rows = conn.execute(
            "SELECT title, url, published_at, collected_at, summary, content, content_status "
            "FROM articles ORDER BY title"
        ).fetchall()
        assert len(rows) == 5
        by_title = {r["title"]: r for r in rows}
        bankier = by_title["PKO Bank Polski zyskuje na giełdzie w Warszawie"]
        assert bankier["content_status"] == "feed_only"
        assert bankier["summary"] == "Summary A"
        assert bankier["content"] == "Summary A"
        assert bankier["collected_at"] == "2026-12-30T12:00:00+00:00"
        assert bankier["published_at"] == "2026-12-30T11:00:00+00:00"
        assert by_title["GPW komunikat"]["content_status"] == "extracted"
        assert by_title["GPW komunikat"]["content"].startswith("long article text")
        assert "Wydarzenie A" in by_title and "Wydarzenie B" in by_title
        assert content_calls.count(cal_link) == 2  # composite hash keeps both items

        # Second run: same feed data dedupes fully; content cache avoids refetch.
        call_count = len(content_calls)
        second = rss.collect_rss_feeds(
            conn,
            feeds=feeds,
            include_yahoo=False,
            fetcher=fetcher,
            content_fetcher=content_fetcher,
            now=now,
        )
        conn.commit()
        assert second.counts["totals"]["inserted"] == 0
        assert second.counts["totals"]["duplicate_url"] == 6
        assert second.counts["totals"]["duplicate_title"] == 1
        assert second.counts["totals"]["skipped_old"] == 1
        assert len(content_calls) == call_count
        assert conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 5
    finally:
        conn.close()


def test_all_feeds_failing_raises_for_runner_retry(tmp_path):
    conn = _conn(tmp_path)
    try:
        with pytest.raises(rss.RssCollectionError, match="all 1 RSS feeds failed"):
            rss.collect_rss_feeds(
                conn,
                feeds=(rss.FeedSource("broken", "https://broken.test/rss"),),
                include_yahoo=False,
                fetcher=lambda url, client=None: (_ for _ in ()).throw(
                    rss.RssError("HTTP 503")
                ),
                fetch_content=False,
            )
    finally:
        conn.close()


def test_savepoint_rollback_discards_titles_and_counts(tmp_path, monkeypatch):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
        fresh = now - timedelta(hours=1)
        feed_b = rss.FeedSource("feed_b", "https://feed-b.test/rss")
        feed_c = rss.FeedSource("feed_c", "https://feed-c.test/rss")
        payloads = {
            feed_b.url: _feed(
                _item("Unique story from feed B", "https://example.com/b1", fresh)
                + _item("Bad item", "https://example.com/b2", fresh)
            ),
            feed_c.url: _feed(
                _item("Unique story from feed B", "https://example.com/c1", fresh)
            ),
        }
        original = rss._store_item

        def flaky(conn_, source_id, item, **kwargs):
            if item.title == "Bad item":
                raise RuntimeError("boom mid-feed")
            return original(conn_, source_id, item, **kwargs)

        monkeypatch.setattr(rss, "_store_item", flaky)

        outcome = rss.collect_rss_feeds(
            conn,
            feeds=(feed_b, feed_c),
            include_yahoo=False,
            fetcher=lambda url, client=None: payloads[url],
            fetch_content=False,
            now=now,
        )
        conn.commit()

        assert outcome.status == "partial"
        assert outcome.counts["feeds"]["feed_b"]["inserted"] == 0
        assert outcome.counts["feeds"]["feed_b"]["error"] == "RuntimeError: boom mid-feed"
        assert outcome.counts["feeds"]["feed_c"]["inserted"] == 1
        assert outcome.counts["totals"]["inserted"] == 1
        rows = conn.execute("SELECT title, url FROM articles").fetchall()
        assert [(r["title"], r["url"]) for r in rows] == [
            ("Unique story from feed B", "https://example.com/c1")
        ]
    finally:
        conn.close()


def test_content_fetch_errors_retry_then_cap(tmp_path, monkeypatch):
    conn = _conn(tmp_path)
    try:
        monkeypatch.setattr(rss, "MAX_CONTENT_ATTEMPTS", 2)
        now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
        feed = rss.FeedSource("feed", "https://feed.test/rss")
        xml = _feed(
            _item(
                "Artykuł do pobrania",
                "https://example.com/article",
                now - timedelta(hours=1),
                "Summary fallback",
            )
        )
        calls: list[str] = []

        def failing_fetcher(url, client=None):
            calls.append(url)
            raise rss.RssError("HTTP 503")

        def run():
            return rss.collect_rss_feeds(
                conn,
                feeds=(feed,),
                include_yahoo=False,
                fetcher=lambda url, client=None: xml,
                content_fetcher=failing_fetcher,
                now=now,
            )

        first = run()
        conn.commit()
        assert first.counts["content"]["fetch_error"] == 1
        row = conn.execute(
            "SELECT content_status, content_attempts, content FROM articles"
        ).fetchone()
        assert tuple(row) == ("fetch_error", 1, "Summary fallback")

        second = run()
        conn.commit()
        assert second.counts["content"]["failed"] == 1
        row = conn.execute(
            "SELECT content_status, content_attempts FROM articles"
        ).fetchone()
        assert tuple(row) == ("failed", 2)

        third = run()
        conn.commit()
        assert third.counts["content"] == {
            "extracted": 0,
            "feed_only": 0,
            "fetch_error": 0,
            "failed": 0,
        }
        assert calls == ["https://example.com/article", "https://example.com/article"]
    finally:
        conn.close()


def test_blocked_domain_and_money_pl_suffix_matching():
    assert rss._is_blocked_host("biznes.bankier.pl") is True
    assert rss._is_blocked_host("m.comparic.pl") is True
    assert rss._is_blocked_host("bankier.pl.evil.test") is False
    assert rss._host_is("notmoney.pl", "money.pl") is False
    assert rss._host_is("www.money.pl", "money.pl") is True


def test_yahoo_ticker_feeds_come_from_active_mappings(tmp_path):
    conn = _conn(tmp_path)
    try:
        aapl = upsert_symbol(conn, "AAPL", "US", asset_class="stock")
        upsert_mapping(conn, aapl, "yahoo_rss", "AAPL")
        off = upsert_symbol(conn, "OFF", "US", asset_class="stock", active=0)
        upsert_mapping(conn, off, "yahoo_rss", "OFF")
        feeds = rss.yahoo_ticker_feeds(conn)
        assert [(f.name, f.url) for f in feeds] == [
            ("yahoo:AAPL", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=AAPL")
        ]
        assert rss.yahoo_feed_url("PKO.WA") == (
            "https://feeds.finance.yahoo.com/rss/2.0/headline?s=PKO.WA"
        )
    finally:
        conn.close()


def test_extract_article_text_uses_money_pl_article_and_blocks_cf_domains():
    long_text = "Akapit artykułu " * 40
    html = f"<html><body><nav>Menu</nav><article>{long_text}</article></body></html>"
    extracted = rss.extract_article_text(html, "https://www.money.pl/gielda/a")
    assert extracted is not None
    assert extracted.startswith("Akapit artykułu")
    assert "Menu" not in extracted
    assert rss.extract_article_text(html, "https://www.bankier.pl/artykul/1") is None


def test_default_rss_fetch_job_registered():
    jobs = default_jobs()
    spec = jobs["rss_fetch"]
    assert spec.func is rss.collect_rss_job
    trigger = build_trigger(spec)
    assert trigger.jitter == 300
    assert trigger.interval.total_seconds() == 3600
