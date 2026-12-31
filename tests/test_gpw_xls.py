"""GPW archive collector guards (Phase 2.1, #11): URL/UI header contract,
no-data detection, BIFF8 header/row parsing, raw archive + checksum caching,
price upsert idempotency, unmapped skip, default job registration."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from app.collectors import gpw_xls
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger
from app.symbols.registry import resolve_symbol
from app.symbols.seed import seed_catalog


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "gpw.db")
    apply_migrations(conn)
    return conn


def test_archive_url_and_fetch_header_contract():
    url = gpw_xls.archive_url("akcje", date(2026, 12, 29))
    assert url == (
        "https://www.gpw.pl/archiwum-notowan"
        "?fetch=1&type=10&instrument=&date=29-12-2026"
    )
    assert gpw_xls.archive_url("indeksy", date(2026, 12, 29)).endswith(
        "?fetch=1&type=1&instrument=&date=29-12-2026"
    )
    assert gpw_xls.archive_url("etf", date(2026, 12, 29)).endswith(
        "?fetch=1&type=241&instrument=&date=29-12-2026"
    )
    assert gpw_xls.archive_url("obligacje", date(2026, 12, 29)).endswith(
        "?fetch=1&type=13&instrument=&date=29-12-2026"
    )
    with pytest.raises(ValueError, match="unknown GPW category"):
        gpw_xls.archive_url("weird", date(2026, 12, 29))

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=gpw_xls.OLE2_MAGIC + b"xls")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        body = gpw_xls.fetch_archive_xls("akcje", date(2026, 12, 29), client=client)
    finally:
        client.close()
    assert body == gpw_xls.OLE2_MAGIC + b"xls"
    assert seen[0].headers["user-agent"] == gpw_xls.USER_AGENT


def test_fetch_returns_none_for_no_data_html_and_raises_on_errors():
    def make_client(content: bytes, status: int = 200, ctype: str = "text/html"):
        return httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    status, content=content, headers={"content-type": ctype}
                )
            )
        )

    html_client = make_client(b"<html>Brak danych</html>")
    try:
        assert gpw_xls.fetch_archive_xls("akcje", date(2026, 12, 26), client=html_client) is None
    finally:
        html_client.close()

    error_client = make_client(b"oops", status=503)
    try:
        with pytest.raises(gpw_xls.GpwArchiveError, match="HTTP 503"):
            gpw_xls.fetch_archive_xls("akcje", date(2026, 12, 29), client=error_client)
    finally:
        error_client.close()

    weird_client = make_client(b"not-xls", ctype="application/octet-stream")
    try:
        with pytest.raises(gpw_xls.GpwArchiveFormatError):
            gpw_xls.fetch_archive_xls("akcje", date(2026, 12, 29), client=weird_client)
    finally:
        weird_client.close()


class _FakeSheet:
    def __init__(self, rows: list[list[object]]) -> None:
        self.rows = rows
        self.nrows = len(rows)
        self.ncols = len(rows[0])

    def cell_value(self, row: int, col: int) -> object:
        return self.rows[row][col]


class _FakeBook:
    def __init__(self, sheet: _FakeSheet) -> None:
        self.sheet = sheet

    def sheet_by_index(self, _index: int) -> _FakeSheet:
        return self.sheet


def test_parse_gpw_xls_extracts_close_and_skips_blank_rows(monkeypatch):
    rows = [
        list(gpw_xls.EXPECTED_HEADERS),
        ["2026-12-29", "PKOBP", "PLPKO0000016", "PLN", 54.0, 56.0, 53.9, 55.2, 1.2, 10, 2, 3, 0, 0, 0],
        ["2026-12-29", "EMPTYCLOSE", "PLX", "PLN", "", "", "", "", "", "", "", "", "", "", ""],
        ["2026-12-29", "", "PLY", "PLN", 1, 1, 1, 1.0, 0, 0, 0, 0, 0, 0, 0],
        ["2026-12-29", "CEEplus", "PL9999998948", "", "", "", "", 2462.03, 1.01, "", "", "", "", "", ""],
    ]
    monkeypatch.setattr(
        gpw_xls.xlrd, "open_workbook", lambda file_contents: _FakeBook(_FakeSheet(rows))
    )

    parsed = gpw_xls.parse_gpw_xls(b"ignored")

    assert [(r.ticker, r.close, r.currency, r.date) for r in parsed] == [
        ("PKOBP", "55.2", "PLN", "2026-12-29"),
        ("CEEplus", "2462.03", None, "2026-12-29"),
    ]


def test_parse_gpw_xls_rejects_header_drift_and_bad_dates(monkeypatch):
    drifted = [list(gpw_xls.EXPECTED_HEADERS)]
    drifted[0][1] = "Ticker"
    monkeypatch.setattr(
        gpw_xls.xlrd, "open_workbook", lambda file_contents: _FakeBook(_FakeSheet(drifted))
    )
    with pytest.raises(gpw_xls.GpwArchiveFormatError, match="header drift"):
        gpw_xls.parse_gpw_xls(b"ignored")

    bad_date = [
        list(gpw_xls.EXPECTED_HEADERS),
        ["29-12-2026", "PKOBP", "", "PLN", 1, 1, 1, 2.0, 0, 0, 0, 0, 0, 0, 0],
    ]
    monkeypatch.setattr(
        gpw_xls.xlrd, "open_workbook", lambda file_contents: _FakeBook(_FakeSheet(bad_date))
    )
    with pytest.raises(gpw_xls.GpwArchiveFormatError, match="invalid date"):
        gpw_xls.parse_gpw_xls(b"ignored")


def test_collect_archives_raw_skips_download_and_upserts_prices(tmp_path):
    conn = _conn(tmp_path)
    try:
        seed_catalog(
            conn,
            {
                "symbols": (
                    {"ticker": "PKOBP", "exchange": "GPW", "asset_class": "stock", "currency": "PLN"},
                    {"ticker": "ETFBW20TR", "exchange": "GPW", "asset_class": "etf", "currency": "PLN"},
                ),
                "mappings": (
                    {"ticker": "PKOBP", "exchange": "GPW", "source": "gpw_xls", "source_symbol": "PKOBP"},
                    {"ticker": "ETFBW20TR", "exchange": "GPW", "source": "gpw_xls", "source_symbol": "ETFBW20TR"},
                ),
            },
        )
        conn.commit()
        calls: list[str] = []

        def fetcher(category, day, client=None):
            calls.append(category)
            return gpw_xls.OLE2_MAGIC + category.encode()

        def parser(raw):
            cat = raw[len(gpw_xls.OLE2_MAGIC):].decode()
            if cat == "akcje":
                return [
                    gpw_xls.GpwPriceRow("PKOBP", "2026-12-29", "55.2", "PLN"),
                    gpw_xls.GpwPriceRow("UNKNOWN", "2026-12-29", "1.0", "PLN"),
                ]
            return [gpw_xls.GpwPriceRow("ETFBW20TR", "2026-12-29", "101.5", "PLN")]

        data_dir = tmp_path / "data"
        outcome = gpw_xls.collect_gpw_archive(
            conn,
            date(2026, 12, 29),
            data_dir=data_dir,
            fetcher=fetcher,
            parser=parser,
            categories=("akcje", "etf"),
        )
        conn.commit()

        assert outcome.status == "ok"
        assert outcome.counts["categories"]["akcje"]["rows"] == 2
        assert outcome.counts["categories"]["akcje"]["stored"] == 1
        assert outcome.counts["categories"]["akcje"]["unmapped"] == 1
        assert outcome.counts["categories"]["akcje"]["cached"] is False
        assert outcome.counts["totals"] == {
            "rows": 3,
            "stored": 2,
            "unmapped": 1,
            "unmapped_sample": ["UNKNOWN"],
            "no_data": [],
        }
        assert calls == ["akcje", "etf"]
        archive = data_dir / "gpw" / "2026-12-29"
        assert (archive / "akcje.xls").read_bytes() == gpw_xls.OLE2_MAGIC + b"akcje"
        assert (archive / "etf.xls").is_file()
        assert len((archive / "checksums.json").read_text(encoding="utf-8")) > 10

        prices = conn.execute(
            "SELECT ticker, close, currency, source FROM prices ORDER BY ticker"
        ).fetchall()
        assert [(r["ticker"], r["close"], r["currency"], r["source"]) for r in prices] == [
            ("ETFBW20TR", "101.5", "PLN", "gpw_xls"),
            ("PKOBP", "55.2", "PLN", "gpw_xls"),
        ]

        second = gpw_xls.collect_gpw_archive(
            conn,
            date(2026, 12, 29),
            data_dir=data_dir,
            fetcher=fetcher,
            parser=parser,
            categories=("akcje", "etf"),
        )
        conn.commit()
        assert calls == ["akcje", "etf"]  # cached raw files: no re-download
        assert second.counts["categories"]["akcje"]["cached"] is True
        assert conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == 2
    finally:
        conn.close()


def test_corrupt_or_mismatched_cache_is_refetched_and_bad_parse_not_cached(tmp_path):
    conn = _conn(tmp_path)
    try:
        seed_catalog(
            conn,
            {
                "symbols": (
                    {"ticker": "PKOBP", "exchange": "GPW", "asset_class": "stock", "currency": "PLN"},
                ),
                "mappings": (
                    {"ticker": "PKOBP", "exchange": "GPW", "source": "gpw_xls", "source_symbol": "PKOBP"},
                ),
            },
        )
        conn.commit()
        data_dir = tmp_path / "data"
        calls: list[str] = []

        def fetcher(category, day, client=None):
            calls.append(category)
            return gpw_xls.OLE2_MAGIC + b"good"

        def parser(raw):
            if raw.endswith(b"bad"):
                raise gpw_xls.GpwArchiveFormatError("cannot open GPW XLS: corrupt")
            return [gpw_xls.GpwPriceRow("PKOBP", "2026-12-29", "55.2", "PLN")]

        collect = lambda: gpw_xls.collect_gpw_archive(  # noqa: E731
            conn,
            date(2026, 12, 29),
            data_dir=data_dir,
            fetcher=fetcher,
            parser=parser,
            categories=("akcje",),
        )

        first = collect()
        assert first.counts["categories"]["akcje"]["cached"] is False
        assert calls == ["akcje"]

        # manifest hash mismatch -> re-fetch
        archive = data_dir / "gpw" / "2026-12-29"
        manifest_path = archive / "checksums.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["akcje"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        second = collect()
        assert second.counts["categories"]["akcje"]["cached"] is False
        assert calls == ["akcje", "akcje"]

        # poisoned cache (parse fails even with matching manifest) -> drop + re-fetch
        poisoned = gpw_xls.OLE2_MAGIC + b"bad"
        (archive / "akcje.xls").write_bytes(poisoned)
        manifest = {"akcje": hashlib.sha256(poisoned).hexdigest()}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        third = collect()
        assert third.counts["categories"]["akcje"]["cached"] is False
        assert calls == ["akcje", "akcje", "akcje"]
        assert (archive / "akcje.xls").read_bytes() == gpw_xls.OLE2_MAGIC + b"good"

        # a fresh parse failure must not leave a cache entry behind
        bad_dir = tmp_path / "bad-data"
        with pytest.raises(gpw_xls.GpwArchiveFormatError, match="corrupt"):
            gpw_xls.collect_gpw_archive(
                conn,
                date(2026, 12, 29),
                data_dir=bad_dir,
                fetcher=lambda category, day, client=None: gpw_xls.OLE2_MAGIC + b"bad",
                parser=parser,
                categories=("akcje",),
            )
        assert not (bad_dir / "gpw" / "2026-12-29" / "akcje.xls").exists()
        assert not (bad_dir / "gpw" / "2026-12-29" / "checksums.json").exists()
    finally:
        conn.close()


def test_collect_records_no_data_without_failing_or_writing_files(tmp_path):
    conn = _conn(tmp_path)
    try:
        calls: list[str] = []

        def no_data_fetcher(category, day, client=None):
            calls.append(category)
            return None

        data_dir = tmp_path / "data"
        outcome = gpw_xls.collect_gpw_archive(
            conn,
            date(2026, 12, 26),
            data_dir=data_dir,
            fetcher=no_data_fetcher,
            categories=("akcje", "indeksy"),
        )
        assert outcome.status == "partial"
        assert outcome.counts["totals"]["no_data"] == ["akcje", "indeksy"]
        assert outcome.counts["categories"]["akcje"] == {"no_data": True, "cached": False}
        assert calls == ["akcje", "indeksy"]
        assert not (data_dir / "gpw").exists()
    finally:
        conn.close()


def test_default_seed_catalog_loads_gpw_archive_symbols_and_mappings(tmp_path):
    conn = _conn(tmp_path)
    try:
        counts = seed_catalog(conn)
        conn.commit()
        assert counts["symbols"] > 500
        assert counts["mappings"] > 500
        pko = resolve_symbol(conn, "gpw_xls", "PKOBP")
        assert pko is not None
        row = conn.execute(
            "SELECT ticker, exchange, asset_class, currency FROM symbols WHERE id = ?", (pko,)
        ).fetchone()
        assert (row["ticker"], row["exchange"], row["asset_class"], row["currency"]) == (
            "PKOBP",
            "GPW",
            "stock",
            "PLN",
        )
        assert resolve_symbol(conn, "gpw_xls", "WIG20") is not None
        assert resolve_symbol(conn, "gpw_xls", "NOT_A_GPW_TICKER") is None
        cee = resolve_symbol(conn, "gpw_xls", "CEEplus")
        assert cee is not None
        assert (
            conn.execute("SELECT ticker FROM symbols WHERE id = ?", (cee,)).fetchone()["ticker"]
            == "CEEPLUS"
        )
    finally:
        conn.close()


def test_default_jobs_schedules_gpw_daily_cron():
    jobs = default_jobs()
    assert set(jobs) == {
        "gpw_xls_daily",
        "rss_fetch",
        "myfund_sync",
        "nbp_fx_daily",
        "stale_source_check",
        "prefilter",
        "triage",
        "synthesis",
        "content_cache",
        "briefing_daily",
                "briefing_delivery",
        "bond_note",
    }
    spec = jobs["gpw_xls_daily"]
    assert spec.func is gpw_xls.collect_gpw_daily_job
    trigger = build_trigger(spec)
    assert trigger.jitter == 900
    assert str(trigger.timezone) == "Europe/Warsaw"
    fields = {field.name: str(field) for field in trigger.fields}
    assert fields["hour"] == "18"
    assert fields["minute"] == "15"
    assert fields["day_of_week"] == "mon-fri"
