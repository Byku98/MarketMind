"""GPW archive XLS collector (Phase 2.1, #11).

Source (verified live 2026-12-30 by market-scout):
``https://www.gpw.pl/archiwum-notowan?fetch=1&type=<T>&instrument=&date=DD-MM-YYYY``
returns legacy BIFF8 ``.xls`` (OLE2) for a session day, or an HTML page
("Brak danych…") for a holiday/weekend/not-yet-published day. Files have one
header row + the same 15 columns for all categories back to 1995. Use an
honest non-browser User-Agent (browser-like UAs get connection resets).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import xlrd

from app.scheduler.runner import JobOutcome
from app.symbols.registry import resolve_symbol

SOURCE = "gpw_xls"
EXCHANGE = "GPW"
ARCHIVE_URL = "https://www.gpw.pl/archiwum-notowan"
USER_AGENT = "MarketMind/0.1 (+https://marketmind.tomaszbyczek.pl)"
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
WARSAW = ZoneInfo("Europe/Warsaw")

GPW_CATEGORIES: dict[str, int] = {
    "akcje": 10,
    "indeksy": 1,
    "etf": 241,
    "obligacje": 13,
}

EXPECTED_HEADERS: tuple[str, ...] = (
    "Data",
    "Nazwa",
    "ISIN",
    "Waluta",
    "Kurs otwarcia",
    "Kurs max",
    "Kurs min",
    "Kurs zamknięcia",
    "Zmiana",
    "Wolumen",
    "Liczba Transakcji",
    "Obrót",
    "Liczba otwartych pozycji",
    "Wartość otwartych pozycji",
    "Cena nominalna",
)


class GpwArchiveError(Exception):
    """Base error for GPW archive collection."""


class GpwArchiveFormatError(GpwArchiveError):
    """Response/body was neither an expected XLS nor an empty-data page."""


@dataclass(frozen=True)
class GpwPriceRow:
    ticker: str
    date: str
    close: str
    currency: str | None


def archive_url(category: str, day: date) -> str:
    """Build the canonical archive fetch URL for one category/date."""
    try:
        type_code = GPW_CATEGORIES[category]
    except KeyError as exc:
        raise ValueError(f"unknown GPW category: {category!r}") from exc
    request = httpx.Request(
        "GET",
        ARCHIVE_URL,
        params={
            "fetch": "1",
            "type": str(type_code),
            "instrument": "",
            "date": day.strftime("%d-%m-%Y"),
        },
    )
    return str(request.url)


def fetch_archive_xls(
    category: str,
    day: date,
    *,
    client: httpx.Client | None = None,
    timeout: float = 30.0,
) -> bytes | None:
    """Download one day/category XLS; return None when no data is published.

    HTTP errors raise (so the job runner retries); an HTML "no data" response
    (holiday/weekend/not yet published) returns None — never an exception.
    """
    url = archive_url(category, day)
    headers = {"User-Agent": USER_AGENT}
    if client is None:
        with httpx.Client(timeout=timeout, follow_redirects=False, headers=headers) as http:
            response = http.get(url)
    else:
        response = client.get(url, headers=headers)
    if response.status_code != 200:
        raise GpwArchiveError(f"GPW archive returned HTTP {response.status_code} for {url}")
    body = response.content
    content_type = response.headers.get("content-type", "").lower()
    if body.startswith(OLE2_MAGIC):
        return body
    if "text/html" in content_type or body.lstrip().startswith(b"<"):
        return None
    raise GpwArchiveFormatError(
        f"unexpected GPW archive body for {url}: content-type={content_type!r}, "
        f"bytes={len(body)}, magic={body[:8].hex()}"
    )


def _number_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value != value:  # NaN
            return None
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return None


def parse_gpw_xls(data: bytes) -> list[GpwPriceRow]:
    """Parse a GPW archive BIFF8 XLS into price rows (header checked)."""
    try:
        book = xlrd.open_workbook(file_contents=data)
        sheet = book.sheet_by_index(0)
    except Exception as exc:  # xlrd raises several error types
        raise GpwArchiveFormatError(f"cannot open GPW XLS: {exc}") from exc
    if sheet.ncols < len(EXPECTED_HEADERS):
        raise GpwArchiveFormatError(
            f"GPW XLS has {sheet.ncols} columns, expected {len(EXPECTED_HEADERS)}"
        )
    headers = tuple(str(sheet.cell_value(0, c)).strip() for c in range(len(EXPECTED_HEADERS)))
    if headers != EXPECTED_HEADERS:
        raise GpwArchiveFormatError(f"GPW XLS header drift: {headers!r}")

    rows: list[GpwPriceRow] = []
    for row_idx in range(1, sheet.nrows):
        ticker = str(sheet.cell_value(row_idx, 1)).strip()
        close = _number_text(sheet.cell_value(row_idx, 7))
        if not ticker or close is None:
            continue
        date_text = str(sheet.cell_value(row_idx, 0)).strip()
        if not date_text:
            continue
        # Data column is text ISO YYYY-MM-DD in all verified archive years.
        try:
            date.fromisoformat(date_text)
        except ValueError as exc:
            raise GpwArchiveFormatError(
                f"invalid date {date_text!r} at row {row_idx}"
            ) from exc
        currency = str(sheet.cell_value(row_idx, 3)).strip() or None
        rows.append(GpwPriceRow(ticker=ticker, date=date_text, close=close, currency=currency))
    return rows


def _read_manifest(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _write_manifest(path: Path, data: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True, indent=2), encoding="utf-8")
    tmp.replace(path)


def _load_or_fetch(
    category: str,
    day: date,
    data_dir: Path,
    *,
    client: httpx.Client | None,
    force: bool,
    fetcher: Callable[..., bytes | None],
) -> tuple[bytes | None, str | None, bool]:
    folder = Path(data_dir) / "gpw" / day.isoformat()
    raw_path = folder / f"{category}.xls"
    manifest_path = folder / "checksums.json"
    manifest = _read_manifest(manifest_path)

    if raw_path.exists() and not force:
        raw = raw_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        known = manifest.get(category)
        if known is None or known == digest:
            if known is None:
                manifest[category] = digest
                _write_manifest(manifest_path, manifest)
            return raw, digest, True

    fetched = fetcher(category, day, client=client)
    if fetched is None:
        return None, None, False
    if not fetched.startswith(OLE2_MAGIC):
        raise GpwArchiveFormatError(f"GPW {category} response is not an OLE2 XLS")
    digest = hashlib.sha256(fetched).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    tmp_path = raw_path.with_suffix(".xls.tmp")
    tmp_path.write_bytes(fetched)
    tmp_path.replace(raw_path)
    manifest[category] = digest
    _write_manifest(manifest_path, manifest)
    return fetched, digest, False


def _store_prices(conn: sqlite3.Connection, rows: Sequence[GpwPriceRow]) -> tuple[int, int]:
    stored = 0
    unmapped = 0
    for row in rows:
        symbol_id = resolve_symbol(conn, SOURCE, row.ticker)
        if symbol_id is None:
            unmapped += 1
            continue
        symbol = conn.execute(
            "SELECT ticker, exchange FROM symbols WHERE id = ?", (symbol_id,)
        ).fetchone()
        conn.execute(
            """
            INSERT INTO prices (ticker, exchange, date, close, currency, source)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (ticker, exchange, date, source)
            DO UPDATE SET close = excluded.close, currency = excluded.currency
            """,
            (
                symbol["ticker"],
                symbol["exchange"],
                row.date,
                row.close,
                row.currency,
                SOURCE,
            ),
        )
        stored += 1
    return stored, unmapped


def collect_gpw_archive(
    conn: sqlite3.Connection,
    day: date,
    *,
    data_dir: Path = Path("data"),
    client: httpx.Client | None = None,
    force: bool = False,
    fetcher: Callable[..., bytes | None] = fetch_archive_xls,
    parser: Callable[[bytes], list[GpwPriceRow]] = parse_gpw_xls,
    categories: Sequence[str] = tuple(GPW_CATEGORIES),
) -> JobOutcome:
    """Fetch/parse/store one trading day's GPW archive for all categories.

    Raw XLS files land under ``<data_dir>/gpw/<YYYY-MM-DD>/<category>.xls``
    with a per-date sha256 manifest; an existing verified file skips the
    download. Re-running the same day upserts prices (no duplicates).
    An HTML no-data response is recorded as ``no_data`` (not a failure).
    """
    counts: dict[str, Any] = {"date": day.isoformat(), "categories": {}, "totals": {}}
    prepared: list[tuple[str, list[GpwPriceRow], str | None, bool]] = []
    for category in categories:
        raw, digest, cached = _load_or_fetch(
            category,
            day,
            data_dir,
            client=client,
            force=force,
            fetcher=fetcher,
        )
        if raw is None:
            counts["categories"][category] = {"no_data": True, "cached": False}
            continue
        rows = parser(raw)
        prepared.append((category, rows, digest, cached))

    total_stored = 0
    total_unmapped = 0
    for category, rows, digest, cached in prepared:
        stored, unmapped = _store_prices(conn, rows)
        total_stored += stored
        total_unmapped += unmapped
        counts["categories"][category] = {
            "rows": len(rows),
            "stored": stored,
            "unmapped": unmapped,
            "cached": cached,
            "sha256": digest,
        }
    counts["totals"] = {
        "rows": sum(int(c.get("rows", 0)) for c in counts["categories"].values()),
        "stored": total_stored,
        "unmapped": total_unmapped,
        "no_data": [
            cat for cat, detail in counts["categories"].items() if detail.get("no_data")
        ],
    }
    return JobOutcome(counts=counts, status="ok")


def collect_gpw_daily_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: collect today's (Europe/Warsaw) GPW archive."""
    today = datetime.now(UTC).astimezone(WARSAW).date()
    return collect_gpw_archive(conn, today)
