"""NBP table A FX reference rates collector (Phase 2.4, #14).

Verified live 2026-12-31: ``GET https://api.nbp.pl/api/exchangerates/tables/A/?format=json``
returns the latest published table (array with table/no/effectiveDate/rates);
mids are PLN per 1 unit of foreign currency, JSON numbers with varying
precision (preserve the raw token — never round-trip through float). Date
endpoint returns 404 on weekends/holidays (normal no-publication signal).
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.collectors.calendar import recent_weekdays
from app.scheduler.runner import JobOutcome

SOURCE = "nbp"
BASE_URL = "https://api.nbp.pl"
WARSAW = ZoneInfo("Europe/Warsaw")
USER_AGENT = "MarketMind/0.1 (+https://marketmind.tomaszbyczek.pl)"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DECIMAL_RE = re.compile(r"^\d+(?:\.\d+)?$")
_CODE_RE = re.compile(r"^[A-Z]{3}$")


class NbpError(Exception):
    """Base error for NBP FX collection."""


@dataclass(frozen=True)
class NbpRate:
    code: str
    mid: str


@dataclass(frozen=True)
class NbpTable:
    table: str
    number: str
    effective_date: str
    rates: tuple[NbpRate, ...]


class _RawNumber(str):
    """Marker for JSON number tokens parsed as their exact source spelling."""


def parse_nbp_table(payload: bytes) -> NbpTable:
    """Parse table A JSON preserving exact ``mid`` decimal strings."""
    try:
        data = json.loads(payload.decode("utf-8"), parse_float=_RawNumber)
    except (UnicodeDecodeError, ValueError) as exc:
        raise NbpError(f"NBP payload is not valid JSON: {type(exc).__name__}") from None
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise NbpError("NBP payload is not a single-table array")
    item: dict[str, Any] = data[0]
    table = str(item.get("table") or "").strip()
    if table != "A":
        raise NbpError(f"unexpected NBP table: {table!r}")
    effective_date = str(item.get("effectiveDate") or "").strip()
    if not _DATE_RE.match(effective_date):
        raise NbpError(f"invalid NBP effectiveDate: {effective_date!r}")
    try:
        date.fromisoformat(effective_date)
    except ValueError:
        raise NbpError(f"invalid NBP effectiveDate: {effective_date!r}") from None
    raw_rates = item.get("rates")
    if not isinstance(raw_rates, list) or not raw_rates:
        raise NbpError("NBP table A has no rates")
    rates: list[NbpRate] = []
    seen: set[str] = set()
    for entry in raw_rates:
        if not isinstance(entry, dict):
            raise NbpError("invalid NBP rate entry")
        code = str(entry.get("code") or "").strip()
        raw_mid = entry.get("mid")
        if not _CODE_RE.match(code):
            raise NbpError(f"invalid NBP currency code: {code!r}")
        if isinstance(raw_mid, bool) or not isinstance(raw_mid, (_RawNumber, int)):
            raise NbpError(f"invalid NBP mid for {code}")
        mid = str(raw_mid).strip()
        if not _DECIMAL_RE.match(mid) or not any(ch not in "0." for ch in mid):
            raise NbpError(f"invalid NBP mid for {code}: {mid!r}")
        if code in seen:
            raise NbpError(f"duplicate NBP currency code: {code}")
        seen.add(code)
        rates.append(NbpRate(code=code, mid=mid))
    number = str(item.get("no") or "").strip()
    return NbpTable(
        table=table,
        number=number,
        effective_date=effective_date,
        rates=tuple(rates),
    )


def fetch_nbp_table_a(
    *,
    day: date | None = None,
    client: httpx.Client | None = None,
    timeout: float = 30.0,
) -> NbpTable | None:
    """Fetch the latest table A (or a specific date: None when unpublished)."""
    path = "/api/exchangerates/tables/A/"
    if day is not None:
        path += f"{day.isoformat()}/"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    url = f"{BASE_URL}{path}"
    params = {"format": "json"}
    try:
        if client is None:
            with httpx.Client(timeout=timeout, headers=headers) as http:
                response = http.get(url, params=params)
        else:
            response = client.get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise NbpError(f"NBP request failed: {type(exc).__name__}") from None
    if response.status_code == 404 and day is not None:
        return None
    if response.status_code != 200:
        raise NbpError(f"NBP table A returned HTTP {response.status_code}")
    content_type = response.headers.get("content-type", "").lower()
    if "json" not in content_type:
        raise NbpError(f"NBP table A returned non-JSON content-type: {content_type!r}")
    return parse_nbp_table(response.content)


def store_nbp_table(conn: sqlite3.Connection, table: NbpTable) -> tuple[bool, int]:
    """Upsert all table A rates as base=CODE, quote=PLN; return (is_new, count)."""
    exists = conn.execute(
        "SELECT 1 FROM fx_rates WHERE date = ? AND source = ? LIMIT 1",
        (table.effective_date, SOURCE),
    ).fetchone()
    is_new = exists is None
    for rate in table.rates:
        conn.execute(
            """
            INSERT INTO fx_rates (date, base, quote, rate, source)
            VALUES (?, ?, 'PLN', ?, ?)
            ON CONFLICT (date, base, quote)
            DO UPDATE SET rate = excluded.rate, source = excluded.source
            """,
            (table.effective_date, rate.code, rate.mid, SOURCE),
        )
    return is_new, len(table.rates)


def collect_nbp_fx(
    conn: sqlite3.Connection,
    *,
    day: date | None = None,
    client: httpx.Client | None = None,
    fetcher: Callable[..., NbpTable | None] = fetch_nbp_table_a,
) -> JobOutcome:
    """Fetch one NBP table A and upsert its rates into fx_rates."""
    table = fetcher(day=day, client=client)
    if table is None:
        return JobOutcome(
            counts={
                "day": day.isoformat() if day else None,
                "no_data": True,
                "effective_date": None,
                "rates": 0,
            },
            status="partial",
        )
    is_new, count = store_nbp_table(conn, table)
    return JobOutcome(
        counts={
            "effective_date": table.effective_date,
            "table": table.table,
            "number": table.number,
            "rates": count,
            "new": is_new,
        },
        status="ok",
    )


def collect_nbp_daily_job(
    conn: sqlite3.Connection,
    *,
    today: date | None = None,
    client: httpx.Client | None = None,
    fetcher: Callable[..., NbpTable | None] = fetch_nbp_table_a,
) -> JobOutcome:
    """Daily entry with date-targeted catch-up over the last 5 weekdays.

    A table not yet published at the 13:00 run is picked up by a later run
    (next day's lookback) via the dated endpoint; holiday 404s are normal
    no-data. Per-date savepoints commit each fetched day before the next
    network call (no write lock held across I/O).
    """
    today = today or datetime.now(UTC).astimezone(WARSAW).date()
    results: dict[str, Any] = {}
    errors = 0
    stored_dates = 0
    no_data = 0
    for day in recent_weekdays(today):
        day_iso = day.isoformat()
        exists = conn.execute(
            "SELECT 1 FROM fx_rates WHERE date = ? AND source = ? LIMIT 1",
            (day_iso, SOURCE),
        ).fetchone()
        if exists:
            results[day_iso] = {"skipped_existing": True}
            continue
        conn.execute("SAVEPOINT nbp_day")
        try:
            outcome = collect_nbp_fx(conn, day=day, client=client, fetcher=fetcher)
        except Exception as exc:  # noqa: BLE001 - per-date isolation
            conn.execute("ROLLBACK TO nbp_day")
            conn.execute("RELEASE nbp_day")
            errors += 1
            results[day_iso] = {"error": f"{type(exc).__name__}: {exc}"}
        else:
            conn.execute("RELEASE nbp_day")
            results[day_iso] = outcome.counts
            if outcome.counts.get("no_data"):
                no_data += 1
            elif outcome.counts.get("rates"):
                stored_dates += 1
    if errors and stored_dates == 0 and no_data == 0:
        raise RuntimeError(f"all NBP catch-up dates failed ({errors} errors)")
    status = "partial" if errors else "ok"
    return JobOutcome(
        counts={
            "dates": results,
            "totals": {"stored_dates": stored_dates, "no_data": no_data, "errors": errors},
        },
        status=status,
    )


def collect_nbp_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: collect latest + catch up missing recent weekdays."""
    return collect_nbp_daily_job(conn)
