"""RSS pipeline collector (Phase 2.2, #12).

Fetches verified feeds (see docs/planning/sources-shortlist.md), parses RSS
on raw bytes, dedupes by normalized URL hash + title similarity window,
stores ``published_at`` vs ``collected_at`` separately, and caches extracted
article text by ``url_hash`` (readability; portal fallbacks). Every feed is
isolated: one broken source never blocks the others.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import httpx
from lxml import html as lxml_html
from readability import Document

from app.scheduler.runner import JobOutcome

# CNBC/Yahoo reject library UAs (403/404); a fixed browser-like UA is required
# for RSS fetching. GPW archive endpoint is separate and uses its honest UA.
RSS_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TITLE_SIMILARITY_THRESHOLD = 0.9
TITLE_SIMILARITY_WINDOW_HOURS = 48
DEFAULT_MAX_AGE_DAYS = 14
DEFAULT_MAX_CONTENT_FETCHES = 50
MAX_CONTENT_ATTEMPTS = 3

_TRACKING_PARAMS = {"tsrc", "feed_item_type", "fbclid", "gclid"}
_BLOCKED_CONTENT_DOMAINS = {"bankier.pl", "comparic.pl", "seekingalpha.com"}
_POLISH_MAP = str.maketrans(
    "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ",
    "acelnoszzACELNOSZZ",
)


class RssError(Exception):
    """Base error for RSS collection."""


class RssFeedFormatError(RssError):
    """Response/body is not a usable RSS/Atom feed."""


class RssCollectionError(RssError):
    """All feeds in a run failed."""


@dataclass(frozen=True)
class FeedSource:
    name: str
    url: str
    max_age_days: int = DEFAULT_MAX_AGE_DAYS
    hash_with_title: bool = False


@dataclass(frozen=True)
class FeedItem:
    title: str
    url: str
    normalized_url: str
    title_norm: str
    published_at: str | None
    published_dt: datetime | None
    summary: str | None


# Verified live by market-scout 2026-12-30. Corrections vs older shortlist:
# bankier /rss/wiadomosci.xml (not /rss/), parkiet /rss_main, strefa /rss.xml,
# gpw plural /rss_komunikaty_prasowe.
DEFAULT_RSS_FEEDS: tuple[FeedSource, ...] = (
    FeedSource("bankier", "https://www.bankier.pl/rss/wiadomosci.xml"),
    FeedSource("parkiet", "https://www.parkiet.com/rss_main"),
    FeedSource("money", "https://www.money.pl/rss/"),
    FeedSource("strefa", "https://strefainwestorow.pl/rss.xml"),
    FeedSource("gpw_press", "https://www.gpw.pl/rss_komunikaty_prasowe"),
    FeedSource(
        "gpw_calendar",
        "https://www.gpw.pl/rss-kalendarium-zdarzen",
        hash_with_title=True,
    ),
    FeedSource("comparic", "https://comparic.pl/feed/"),
    FeedSource(
        "cnbc_top",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
    ),
)

SUPPLEMENTARY_RSS_FEEDS: tuple[FeedSource, ...] = (
    FeedSource("bankier_markets", "https://www.bankier.pl/rss/gielda.xml"),
    FeedSource(
        "cnbc_markets",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
    ),
    FeedSource("seeking_alpha", "https://seekingalpha.com/market_currents.xml"),
    FeedSource("analizy", "https://www.analizy.pl/rss"),
    FeedSource("gpw_company", "https://www.gpw.pl/rss_komunikaty"),
)


def normalize_url(url: str) -> str:
    """Canonical URL for dedupe: lowercase host, drop tracking params/fragment."""
    parts = urlsplit(url.strip())
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in _TRACKING_PARAMS
    ]
    query.sort()
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path, urlencode(query), "")
    )


def normalize_title(title: str) -> str:
    """Accent/punctuation-insensitive title key for similarity dedupe."""
    text = html_lib.unescape(html_lib.unescape(title or ""))
    text = text.translate(_POLISH_MAP)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def clean_text(raw: str | None) -> str | None:
    """Decode entities (twice), strip HTML tags, collapse whitespace."""
    if not raw:
        return None
    text = html_lib.unescape(html_lib.unescape(str(raw)))
    try:
        root = lxml_html.fragment_fromstring(text, create_parent="div")
        for bad in root.xpath(".//script | .//style"):
            bad.drop_tree()
        text = " ".join(root.itertext())
    except Exception:  # malformed HTML fragment
        text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def article_url_hash(normalized_url: str, title_norm: str, hash_with_title: bool) -> str:
    key = f"{normalized_url}\n{title_norm}" if hash_with_title else normalized_url
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _parse_pubdate(entry: Any) -> tuple[str | None, datetime | None]:
    raw = entry.get("published") or entry.get("updated")
    if raw:
        try:
            parsed = parsedate_to_datetime(str(raw))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            parsed = parsed.astimezone(UTC)
            return parsed.isoformat(timespec="seconds"), parsed
        except (TypeError, ValueError):
            pass
    parsed_tuple = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed_tuple:
        try:
            from datetime import datetime as _datetime

            parsed = _datetime(*parsed_tuple[:6], tzinfo=UTC)
            return parsed.isoformat(timespec="seconds"), parsed
        except (TypeError, ValueError):
            pass
    return None, None


def parse_rss(data: bytes, *, hash_with_title: bool = False) -> list[FeedItem]:
    """Parse raw feed bytes into FeedItems; reject HTML/non-feed payloads."""
    parsed = feedparser.parse(data)
    if not parsed.get("version"):
        raise RssFeedFormatError("payload is not an RSS/Atom feed")
    items: list[FeedItem] = []
    for entry in parsed.entries:
        title = clean_text(entry.get("title")) or ""
        link = str(entry.get("link") or "").strip()
        if not title or not link:
            continue
        normalized = normalize_url(link)
        if not normalized:
            continue
        title_norm = normalize_title(title)
        published_at, published_dt = _parse_pubdate(entry)
        raw_summary = entry.get("summary") or entry.get("description")
        if not raw_summary and entry.get("content"):
            raw_summary = entry["content"][0].get("value")
        items.append(
            FeedItem(
                title=title,
                url=link,
                normalized_url=normalized,
                title_norm=title_norm,
                published_at=published_at,
                published_dt=published_dt,
                summary=clean_text(raw_summary),
            )
        )
    return items


def fetch_feed_bytes(
    url: str,
    *,
    client: httpx.Client | None = None,
    timeout: float = 30.0,
) -> bytes:
    headers = {
        "User-Agent": RSS_USER_AGENT,
        "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.1",
    }
    if client is None:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as http:
            response = http.get(url)
    else:
        response = client.get(url, headers=headers)
    if response.status_code != 200:
        raise RssError(f"feed returned HTTP {response.status_code}: {url}")
    content_type = response.headers.get("content-type", "").lower()
    body = response.content
    if "text/html" in content_type or body.lstrip().lower().startswith(
        (b"<!doctype html", b"<html")
    ):
        raise RssFeedFormatError(f"feed returned HTML instead of RSS: {url}")
    return body


def fetch_article_html(
    url: str,
    *,
    client: httpx.Client | None = None,
    timeout: float = 20.0,
) -> str:
    headers = {
        "User-Agent": RSS_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    if client is None:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as http:
            response = http.get(url)
    else:
        response = client.get(url, headers=headers)
    if response.status_code != 200:
        raise RssError(f"article returned HTTP {response.status_code}: {url}")
    return response.text


def _hostname(url: str) -> str:
    return urlsplit(url).netloc.lower().removeprefix("www.")


def _host_is(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _is_blocked_host(host: str) -> bool:
    return any(_host_is(host, blocked) for blocked in _BLOCKED_CONTENT_DOMAINS)


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def extract_article_text(html: str, url: str) -> str | None:
    """Extract readable article text; returns None for blocked/noisy pages."""
    host = _hostname(url)
    if _is_blocked_host(host):
        return None
    if _host_is(host, "money.pl"):
        # readability picks the wrong container on money.pl; prefer <article>.
        try:
            tree = lxml_html.fromstring(html)
            for node in tree.xpath("//article"):
                for bad in node.xpath(".//script | .//style | .//nav | .//aside"):
                    bad.drop_tree()
                text = _squash(node.text_content())
                if len(text) >= 200:
                    return text
        except Exception:  # malformed HTML
            pass
    try:
        summary_html = Document(html).summary()
        text = _squash(lxml_html.fromstring(summary_html).text_content())
        if len(text) >= 200:
            return text
    except Exception:  # readability failure -> caller falls back to summary
        pass
    return None


def _similar_title(title_norm: str, existing: Sequence[str]) -> bool:
    if len(title_norm) < 10:
        return any(title_norm == other for other in existing)
    title_digits = re.findall(r"\d+", title_norm)
    for other in existing:
        if title_norm == other:
            return True
        # Headline updates that differ only by a number (3,4 -> 3,8 proc;
        # WIG20 -> WIG30) are distinct articles, never duplicates.
        if re.findall(r"\d+", other) != title_digits:
            continue
        if len(other) >= 10 and SequenceMatcher(None, title_norm, other).ratio() >= (
            TITLE_SIMILARITY_THRESHOLD
        ):
            return True
    return False


def _ensure_source(conn: sqlite3.Connection, feed: FeedSource) -> int:
    row = conn.execute(
        "SELECT id FROM sources WHERE kind = 'rss' AND name = ?", (feed.name,)
    ).fetchone()
    if row is not None:
        conn.execute("UPDATE sources SET url = ?, active = 1 WHERE id = ?", (feed.url, row["id"]))
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO sources (kind, name, url, active) VALUES ('rss', ?, ?, 1)",
        (feed.name, feed.url),
    )
    return int(cur.lastrowid)


def yahoo_feed_url(source_symbol: str) -> str:
    """Yahoo per-ticker RSS URL from the symbol's yahoo_rss mapping."""
    request = httpx.Request(
        "GET",
        "https://feeds.finance.yahoo.com/rss/2.0/headline",
        params={"s": source_symbol},
    )
    return str(request.url)


def yahoo_ticker_feeds(conn: sqlite3.Connection) -> list[FeedSource]:
    """One dynamic Yahoo feed per active symbol with an active yahoo_rss mapping."""
    rows = conn.execute(
        """
        SELECT m.source_symbol
        FROM symbol_mappings AS m
        JOIN symbols AS s ON s.id = m.symbol_id
        WHERE m.source = 'yahoo_rss' AND m.active = 1 AND s.active = 1
        ORDER BY m.source_symbol
        """
    ).fetchall()
    return [
        FeedSource(name=f"yahoo:{row['source_symbol']}", url=yahoo_feed_url(row["source_symbol"]))
        for row in rows
    ]


def _store_item(
    conn: sqlite3.Connection,
    source_id: int,
    item: FeedItem,
    *,
    hash_with_title: bool,
    now_iso: str,
    recent_titles: list[str],
) -> str:
    url_hash = article_url_hash(item.normalized_url, item.title_norm, hash_with_title)
    exists = conn.execute(
        "SELECT 1 FROM articles WHERE url_hash = ?", (url_hash,)
    ).fetchone()
    if exists:
        return "duplicate_url"
    # Composite-hash feeds (GPW calendar) legitimately have many near-similar
    # event titles on the same link; exact duplicates collapse via url_hash.
    if not hash_with_title and _similar_title(item.title_norm, recent_titles):
        return "duplicate_title"
    content_hash = (
        hashlib.sha256(item.summary.encode("utf-8")).hexdigest() if item.summary else None
    )
    conn.execute(
        """
        INSERT INTO articles
            (url_hash, source_id, title, url, published_at, collected_at, content_hash, summary)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            url_hash,
            source_id,
            item.title,
            item.url,
            item.published_at,
            now_iso,
            content_hash,
            item.summary,
        ),
    )
    if not hash_with_title:
        recent_titles.append(item.title_norm)
    return "inserted"


def populate_article_content(
    conn: sqlite3.Connection,
    *,
    limit: int = DEFAULT_MAX_CONTENT_FETCHES,
    client: httpx.Client | None = None,
    fetcher: Callable[..., str] = fetch_article_html,
    extractor: Callable[[str, str], str | None] = extract_article_text,
    now: datetime | None = None,
) -> dict[str, int]:
    """Fetch/extract text for pending articles, cached by url_hash.

    Blocked domains (Cloudflare/paywall-only) skip HTTP and store the cleaned
    feed summary as terminal ``feed_only``. Transient fetch errors become
    retryable ``fetch_error`` until ``MAX_CONTENT_ATTEMPTS`` then terminal
    ``failed``; extraction misses with a summary are terminal ``feed_only``.
    Failures never raise into the feed run.
    """
    counts = {"extracted": 0, "feed_only": 0, "fetch_error": 0, "failed": 0}
    rows = conn.execute(
        """
        SELECT url_hash, url, summary, content_attempts
        FROM articles
        WHERE content_status IS NULL OR content_status = 'fetch_error'
        ORDER BY collected_at DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    now_iso = (now or datetime.now(UTC)).isoformat(timespec="seconds")

    def _update(
        url_hash: str, text: str | None, status: str, attempts: int
    ) -> None:
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None
        conn.execute(
            """
            UPDATE articles
            SET content = ?, content_status = ?, fetched_at = ?,
                content_hash = COALESCE(?, content_hash), content_attempts = ?
            WHERE url_hash = ?
            """,
            (text, status, now_iso, content_hash, attempts, url_hash),
        )
        counts[status] += 1

    for row in rows:
        url = row["url"]
        summary = row["summary"]
        attempts = int(row["content_attempts"] or 0) + 1
        if _is_blocked_host(_hostname(url)):
            _update(row["url_hash"], summary, "feed_only", attempts)
            continue
        try:
            page = fetcher(url, client=client)
        except Exception:  # noqa: BLE001 - transient per-article fetch error
            status = "fetch_error" if attempts < MAX_CONTENT_ATTEMPTS else "failed"
            _update(row["url_hash"], summary, status, attempts)
            continue
        try:
            extracted = extractor(page, url) if page else None
        except Exception:  # noqa: BLE001 - extraction failure is not retryable
            extracted = None
        if extracted:
            _update(row["url_hash"], extracted, "extracted", attempts)
        elif summary:
            _update(row["url_hash"], summary, "feed_only", attempts)
        else:
            _update(row["url_hash"], None, "failed", attempts)
    return counts


def collect_rss_feeds(
    conn: sqlite3.Connection,
    *,
    feeds: Sequence[FeedSource] | None = None,
    include_yahoo: bool = True,
    client: httpx.Client | None = None,
    fetcher: Callable[..., bytes] = fetch_feed_bytes,
    parser: Callable[..., list[FeedItem]] = parse_rss,
    content_fetcher: Callable[..., str] = fetch_article_html,
    content_extractor: Callable[[str, str], str | None] = extract_article_text,
    fetch_content: bool = True,
    max_content_fetches: int = DEFAULT_MAX_CONTENT_FETCHES,
    now: datetime | None = None,
) -> JobOutcome:
    """Collect all feeds; isolate failures; dedupe; optionally fetch content."""
    now = now or datetime.now(UTC)
    now_iso = now.isoformat(timespec="seconds")
    feed_list = list(DEFAULT_RSS_FEEDS if feeds is None else feeds)
    if include_yahoo:
        feed_list.extend(yahoo_ticker_feeds(conn))

    window_start = (now - timedelta(hours=TITLE_SIMILARITY_WINDOW_HOURS)).isoformat(
        timespec="seconds"
    )
    composite_names = sorted({feed.name for feed in feed_list if feed.hash_with_title})
    titles_sql = (
        "SELECT a.title FROM articles AS a JOIN sources AS s ON s.id = a.source_id "
        "WHERE a.collected_at >= ?"
    )
    titles_params: list[Any] = [window_start]
    if composite_names:
        placeholders = ",".join("?" for _ in composite_names)
        titles_sql += f" AND s.name NOT IN ({placeholders})"
        titles_params.extend(composite_names)
    recent_titles = [
        normalize_title(row["title"])
        for row in conn.execute(titles_sql, titles_params).fetchall()
    ]

    per_feed: dict[str, dict[str, Any]] = {}
    failed_feeds = 0
    totals = {
        "items": 0,
        "inserted": 0,
        "duplicate_url": 0,
        "duplicate_title": 0,
        "skipped_old": 0,
    }
    for feed in feed_list:
        result: dict[str, Any] = {
            "items": 0,
            "inserted": 0,
            "duplicate_url": 0,
            "duplicate_title": 0,
            "skipped_old": 0,
        }
        # Work on a copy: titles/counters from a rolled-back feed must never
        # leak into later feeds or the totals.
        local_titles = list(recent_titles)
        conn.execute("SAVEPOINT rss_feed")
        try:
            source_id = _ensure_source(conn, feed)
            raw = fetcher(feed.url, client=client)
            items = parser(raw, hash_with_title=feed.hash_with_title)
            result["items"] = len(items)
            cutoff = now - timedelta(days=feed.max_age_days)
            for item in items:
                if item.published_dt is not None and item.published_dt < cutoff:
                    result["skipped_old"] += 1
                    continue
                status = _store_item(
                    conn,
                    source_id,
                    item,
                    hash_with_title=feed.hash_with_title,
                    now_iso=now_iso,
                    recent_titles=local_titles,
                )
                result[status] += 1
        except Exception as exc:  # noqa: BLE001 - per-source isolation
            conn.execute("ROLLBACK TO rss_feed")
            conn.execute("RELEASE rss_feed")
            failed_feeds += 1
            result = {
                "items": 0,
                "inserted": 0,
                "duplicate_url": 0,
                "duplicate_title": 0,
                "skipped_old": 0,
                "error": f"{type(exc).__name__}: {exc}",
            }
        else:
            conn.execute("RELEASE rss_feed")
            recent_titles = local_titles
        per_feed[feed.name] = result
        for key in totals:
            totals[key] += int(result[key])

    if feed_list and failed_feeds == len(feed_list):
        raise RssCollectionError(
            f"all {len(feed_list)} RSS feeds failed; first error: "
            f"{next(iter(per_feed.values())).get('error')}"
        )

    content_counts = (
        populate_article_content(
            conn,
            limit=max_content_fetches,
            client=client,
            fetcher=content_fetcher,
            extractor=content_extractor,
            now=now,
        )
        if fetch_content
        else None
    )
    counts = {"feeds": per_feed, "totals": totals, "content": content_counts}
    status = "partial" if failed_feeds else "ok"
    return JobOutcome(counts=counts, status=status)


def collect_rss_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: collect all configured RSS feeds."""
    return collect_rss_feeds(conn)
