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
from datetime import UTC, date, datetime, timedelta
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
    if value is None or isinstance(value, bool):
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


def _cache_paths(data_dir: Path, day: date, category: str) -> tuple[Path, Path]:
    folder = Path(data_dir) / "gpw" / day.isoformat()
    return folder / f"{category}.xls", folder / "checksums.json"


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


def _drop_cache(raw_path: Path, manifest_path: Path, category: str) -> None:
    if raw_path.exists():
        raw_path.unlink()
    manifest = _read_manifest(manifest_path)
    if category in manifest:
        manifest.pop(category)
        _write_manifest(manifest_path, manifest)


def _read_cached(
    raw_path: Path, manifest: dict[str, str], category: str
) -> tuple[bytes, str] | None:
    if not raw_path.exists():
        return None
    raw = raw_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    known = manifest.get(category)
    if known is not None and known != digest:
        return None
    return raw, digest


def _write_cache(raw_path: Path, manifest_path: Path, category: str, raw: bytes) -> str:
    digest = hashlib.sha256(raw).hexdigest()
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = raw_path.with_suffix(".xls.tmp")
    tmp_path.write_bytes(raw)
    tmp_path.replace(raw_path)
    manifest = _read_manifest(manifest_path)
    manifest[category] = digest
    _write_manifest(manifest_path, manifest)
    return digest


def _store_prices(
    conn: sqlite3.Connection, rows: Sequence[GpwPriceRow]
) -> tuple[int, int, list[str]]:
    stored = 0
    unmapped: list[str] = []
    for row in rows:
        symbol_id = resolve_symbol(conn, SOURCE, row.ticker)
        if symbol_id is None:
            unmapped.append(row.ticker)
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
    return stored, len(unmapped), sorted(set(unmapped))[:10]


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
    download. Raw files are only cached **after** parsing succeeds, and a
    corrupt/unparseable cache entry is dropped and re-fetched. Re-running the
    same day upserts prices (no duplicates). An HTML no-data response is
    recorded as ``no_data`` (not an exception); all-no-data yields
    ``partial`` status.
    """
    counts: dict[str, Any] = {"date": day.isoformat(), "categories": {}, "totals": {}}
    prepared: list[tuple[str, list[GpwPriceRow], str, bool]] = []
    for category in categories:
        raw_path, manifest_path = _cache_paths(data_dir, day, category)
        manifest = _read_manifest(manifest_path)
        rows: list[GpwPriceRow] | None = None
        digest: str | None = None
        cached = False

        if not force:
            cached_pair = _read_cached(raw_path, manifest, category)
            if cached_pair is not None:
                raw, cached_digest = cached_pair
                try:
                    rows = parser(raw)
                except Exception:  # noqa: BLE001 - poisoned cache: drop and refetch
                    _drop_cache(raw_path, manifest_path, category)
                else:
                    digest = cached_digest
                    cached = True
                    if manifest.get(category) != digest:
                        manifest = _read_manifest(manifest_path)
                        manifest[category] = digest
                        _write_manifest(manifest_path, manifest)

        if rows is None:
            fetched = fetcher(category, day, client=client)
            if fetched is None:
                _drop_cache(raw_path, manifest_path, category)
                counts["categories"][category] = {"no_data": True, "cached": False}
                continue
            if not fetched.startswith(OLE2_MAGIC):
                raise GpwArchiveFormatError(f"GPW {category} response is not an OLE2 XLS")
            rows = parser(fetched)  # parse BEFORE caching; failures never poison cache
            digest = _write_cache(raw_path, manifest_path, category, fetched)

        assert digest is not None
        prepared.append((category, rows, digest, cached))

    total_stored = 0
    total_unmapped = 0
    unmapped_sample: list[str] = []
    for category, rows, digest, cached in prepared:
        stored, unmapped, sample = _store_prices(conn, rows)
        total_stored += stored
        total_unmapped += unmapped
        unmapped_sample.extend(sample)
        counts["categories"][category] = {
            "rows": len(rows),
            "stored": stored,
            "unmapped": unmapped,
            "unmapped_sample": sample,
            "cached": cached,
            "sha256": digest,
        }
    no_data = [cat for cat, detail in counts["categories"].items() if detail.get("no_data")]
    counts["totals"] = {
        "rows": sum(int(c.get("rows", 0)) for c in counts["categories"].values()),
        "stored": total_stored,
        "unmapped": total_unmapped,
        "unmapped_sample": sorted(set(unmapped_sample))[:10],
        "no_data": no_data,
    }
    status = "partial" if total_stored == 0 and no_data else "ok"
    return JobOutcome(counts=counts, status=status)


def _recent_weekdays(today: date, days: int = 5) -> list[date]:
    result: list[date] = []
    cursor = today
    while len(result) < days:
        if cursor.weekday() < 5:
            result.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(result))


def collect_gpw_daily_job(
    conn: sqlite3.Connection, *, today: date | None = None
) -> JobOutcome:
    """Scheduled entry: collect today's GPW archive plus missing recent weekdays.

    A late publication or exhausted retries must not lose a session, so each
    run checks the last 5 weekdays and fetches any date with no stored GPW
    prices yet (holiday/no-data days are harmless no-ops). Per-date savepoints
    isolate failures; all-failed raises for the runner retry.
    """
    today = today or datetime.now(UTC).astimezone(WARSAW).date()
    if not conn.in_transaction:
        conn.execute("BEGIN")
    results: dict[str, Any] = {}
    errors = 0
    stored_total = 0
    attempted = 0
    for day in _recent_weekdays(today):
        day_iso = day.isoformat()
        exists = conn.execute(
            "SELECT 1 FROM prices WHERE source = ? AND date = ? LIMIT 1",
            (SOURCE, day_iso),
        ).fetchone()
        if exists:
            results[day_iso] = {"skipped_existing": True}
            continue
        conn.execute("SAVEPOINT gpw_day")
        try:
            outcome = collect_gpw_archive(conn, day)
        except Exception as exc:  # noqa: BLE001 - per-date isolation
            conn.execute("ROLLBACK TO gpw_day")
            conn.execute("RELEASE gpw_day")
            errors += 1
            results[day_iso] = {"error": f"{type(exc).__name__}: {exc}"}
        else:
            conn.execute("RELEASE gpw_day")
            results[day_iso] = outcome.counts
            stored_total += int(outcome.counts.get("totals", {}).get("stored", 0))
            attempted += 1
    if errors and attempted == 0 and stored_total == 0:
        conn.rollback()
        raise RuntimeError(f"all GPW catch-up dates failed ({errors} errors)")
    status = "partial" if errors else "ok"
    return JobOutcome(
        counts={"dates": results, "totals": {"stored": stored_total, "errors": errors}},
        status=status,
    )
