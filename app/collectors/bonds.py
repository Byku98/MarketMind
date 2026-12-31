"""Bond screening data collector (Phase 3.7, #34).

Official offer pages are primary; the pinned community parameter cache is a
cross-check/fallback for fee/margin parameters. NBP reference rate XML and
GUS CPI yoy CSV supply the benchmark rates. Every fetch failure is isolated
and converted into explicit insufficient-data reasons, never stale reuse.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import UTC, date, datetime
from decimal import Decimal
from html import unescape
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.bonds.note import (
    TYPE_DEFAULT_CATEGORY,
    TYPES,
    _dec,
    evaluate_bond_note,
    store_bond_note,
)
from app.scheduler.runner import JobOutcome

WARSAW = ZoneInfo("Europe/Warsaw")
SOURCE = "bonds"
USER_AGENT = "MarketMind/0.1 (+https://marketmind.tomaszbyczek.pl)"
# NBP static host rejects Accept: application/xml with HTTP 406; */* works across sources.
HTTP_HEADERS = {"User-Agent": USER_AGENT, "Accept": "*/*"}
OFFICIAL_BASE = "https://www.obligacjeskarbowe.pl/oferta/"
OFFICIAL_SLUGS = {
    "EDO": "obligacje-10-letnie-edo",
    "COI": "obligacje-4-letnie-coi",
    "ROS": "obligacje-6-letnie-ros",
    "ROD": "obligacje-12-letnie-rod",
    "TOS": "obligacje-3-letnie-tos",
    "OTS": "obligacje-3-miesieczne-ots",
    "ROR": "obligacje-1-roczne-ror",
    "DOR": "obligacje-2-letnie-dor",
}
NBP_REF_URL = "https://static.nbp.pl/dane/stopy/stopy_procentowe.xml"
GUS_CPI_URL = (
    "https://stat.gov.pl/download/gfx/portalinformacyjny/pl/"
    "defaultstronaopisowa/4741/1/1/"
    "miesieczne_wskazniki_cen_towarow_i_uslug_konsumpcyjnych_od_1982_roku__3.csv"
)
COMMUNITY_COMMIT = "78b972cd5cc57856377e69e9d6de7f62be481760"
COMMUNITY_CACHE_URL = (
    "https://raw.githubusercontent.com/0xbartix/portfel-dane/"
    f"{COMMUNITY_COMMIT}/dane/obligacje_cache.json"
)
GUS_CPI_PRESENTATION = "Analogiczny miesiąc poprzedniego roku = 100"


class BondFetchError(Exception):
    """Source fetch/parse error (never includes secrets)."""


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _num_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        number = value
    else:
        number = _dec(value)
    if number is None:
        return None
    normalized = number.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def _clean_html_text(html: str) -> str:
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    text = text.replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _parse_pl_date(value: str) -> date | None:
    try:
        day, month, year = value.split(".")
        return date(int(year), int(month), int(day))
    except (ValueError, AttributeError):
        return None


def _maturity_from_code(code: str | None) -> date | None:
    if not code:
        return None
    match = re.match(r"^[A-Z]{3}(\d{2})(\d{2})$", code)
    if not match:
        return None
    month = int(match.group(1))
    year_two = int(match.group(2))
    year = 2000 + year_two if year_two < 70 else 1900 + year_two
    if not (1 <= month <= 12):
        return None
    return date(year, month, 1)


def _tenor_months(start: date | None, maturity: date | None) -> int | None:
    if start is None or maturity is None:
        return None
    months = (maturity.year - start.year) * 12 + (maturity.month - start.month)
    return months if months > 0 else None


def parse_nbp_ref(xml_text: str) -> dict[str, Any]:
    try:
        root = ET.fromstring(xml_text.lstrip("\ufeff").strip())
    except ET.ParseError as exc:
        raise BondFetchError(f"NBP XML parse error: {exc}") from None
    publication = root.attrib.get("data_publikacji") or ""
    for item in root.iter("pozycja"):
        if item.attrib.get("id") != "ref":
            continue
        rate = _dec(item.attrib.get("oprocentowanie"))
        if rate is None or rate <= 0:
            raise BondFetchError("NBP XML ref rate missing/invalid")
        return {
            "value": _num_str(rate),
            "effective_date": item.attrib.get("obowiazuje_od") or publication,
            "publication_date": publication or item.attrib.get("obowiazuje_od"),
        }
    raise BondFetchError("NBP XML missing ref position")


def parse_gus_cpi(csv_text: str) -> dict[str, Any]:
    reader = csv.reader(io.StringIO(csv_text), delimiter=";")
    latest: tuple[int, int, Decimal, list[str]] | None = None
    for row in reader:
        if len(row) < 6:
            continue
        if row[2].strip() != GUS_CPI_PRESENTATION:
            continue
        value_text = row[5].strip()
        if not value_text:
            continue
        try:
            year = int(row[3].strip())
            month = int(row[4].strip())
        except ValueError:
            continue
        if not (1 <= month <= 12):
            continue
        index = _dec(value_text)
        if index is None:
            continue
        if latest is None or (year, month) > (latest[0], latest[1]):
            latest = (year, month, index, row)
    if latest is None:
        raise BondFetchError("GUS CPI CSV has no filled yoy row")
    year, month, index, row = latest
    yoy = index - Decimal(100)
    return {
        "yoy": _num_str(yoy),
        "month": f"{year:04d}-{month:02d}",
        "index": _num_str(index),
        "raw_row": ";".join(row),
    }


def parse_community_cache(text: str) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise BondFetchError(f"community cache JSON parse error: {exc}") from None
    if not isinstance(data, dict):
        raise BondFetchError("community cache JSON is not an object")
    parsed: dict[str, dict[str, Any]] = {}
    for code, entry in data.items():
        if not isinstance(code, str) or not isinstance(entry, dict):
            continue
        parsed[code] = {
            "r1": entry.get("r1"),
            "marza": entry.get("marza"),
            "oplata": entry.get("oplata"),
            "sprzedaz": str(entry.get("sprzedaz") or ""),
        }
    return parsed


def _parse_official_fee(text: str) -> str | None:
    section_match = re.search(
        r"Wcześniejsze zakończenie oszczędzania(.{0,1800})", text, re.I
    )
    section = section_match.group(1) if section_match else text
    if re.search(r"bez żadnych opłat", section, re.I):
        return "0"
    matches = re.findall(
        r"opłata wynosi\s+([0-9]+(?:[.,][0-9]+)?)\s*zł\s+od każdej obligacji",
        section,
        re.I,
    )
    if not matches:
        return None
    return _num_str(_dec(matches[-1]))


def parse_official_offer(
    html: str, type_code: str, *, now: date | None = None
) -> dict[str, Any]:
    text = _clean_html_text(html)
    series_match = re.search(r"Seria\s+([A-Z]{3}\d{4})", text)
    if not series_match:
        raise BondFetchError(f"official page {type_code}: series not found")
    code = series_match.group(1)
    first_match = re.search(
        r"Oprocentowanie\s+([0-9]+(?:[.,][0-9]+)?)\s*%", text, re.I
    )
    if not first_match:
        raise BondFetchError(f"official page {type_code}: first-period rate not found")
    first_rate = _dec(first_match.group(1))
    block_start = series_match.start()
    block = text[block_start : block_start + 1400]
    margin = None
    margin_match = re.search(
        r"mar[zż]a\s+([0-9]+(?:[.,][0-9]+)?)\s*%", block, re.I
    )
    if margin_match:
        margin = _dec(margin_match.group(1))
    else:
        nbp_match = re.search(
            r"NBP\s*\+\s*([0-9]+(?:[.,][0-9]+)?)\s*%", block, re.I
        )
        if nbp_match:
            margin = _dec(nbp_match.group(1))
    block_lower = block.lower()
    if "inflacja" in block_lower:
        category = "inflation_linked"
    elif "stopa referencyjna" in block_lower or "nbp+" in block_lower:
        category = "ref_linked"
    elif "stałe" in block_lower or "stałym" in block_lower:
        category = "fixed"
    else:
        category = TYPE_DEFAULT_CATEGORY.get(type_code)
    sale_match = re.search(
        r"Sprzeda[zż]:\s*(\d{2}\.\d{2}\.\d{4})\s*[–-]\s*(\d{2}\.\d{2}\.\d{4})",
        text,
        re.I,
    )
    sale_start = _parse_pl_date(sale_match.group(1)) if sale_match else None
    sale_end = _parse_pl_date(sale_match.group(2)) if sale_match else None
    maturity = _maturity_from_code(code)
    tenor = _tenor_months(sale_start or now, maturity)
    return {
        "code": code,
        "category": category,
        "first_rate": _num_str(first_rate),
        "margin": _num_str(margin),
        "early_redemption_fee": _parse_official_fee(text),
        "sale_window": (
            {"start": sale_start.isoformat(), "end": sale_end.isoformat()}
            if sale_start is not None and sale_end is not None
            else None
        ),
        "maturity_date": maturity.isoformat() if maturity else None,
        "tenor_months": tenor,
        "source": "official",
    }


def _fetch_text(
    client: httpx.Client, url: str, *, encoding: str | None = None
) -> str:
    try:
        response = client.get(url)
    except httpx.HTTPError as exc:
        raise BondFetchError(f"transport error: {type(exc).__name__}") from None
    if response.status_code != 200:
        raise BondFetchError(f"HTTP {response.status_code}")
    if encoding:
        return response.content.decode(encoding, errors="replace")
    return response.text


def _community_fallback_entry(
    community: dict[str, dict[str, Any]],
    type_code: str,
    current_month: str,
    now: date,
) -> dict[str, Any] | None:
    candidates = [
        (code, entry)
        for code, entry in community.items()
        if code.startswith(type_code) and entry.get("sprzedaz") == current_month
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    code, entry = candidates[-1]
    category = TYPE_DEFAULT_CATEGORY[type_code]
    margin = None if category == "fixed" else _num_str(entry.get("marza"))
    maturity = _maturity_from_code(code)
    month_start = date(
        int(current_month[:4]), int(current_month[5:7]), 1
    )
    next_month = date(
        month_start.year + (month_start.month // 12),
        (month_start.month % 12) + 1,
        1,
    ) - date.resolution
    sale_window = {
        "start": month_start.isoformat(),
        "end": next_month.isoformat(),
    }
    return {
        "code": code,
        "category": category,
        "first_rate": _num_str(entry.get("r1")),
        "margin": margin,
        "early_redemption_fee": _num_str(entry.get("oplata")),
        "sale_window": sale_window,
        "maturity_date": maturity.isoformat() if maturity else None,
        "tenor_months": _tenor_months(now.replace(day=1), maturity),
        "source": "community_pinned",
        "conflicts": [],
    }


def build_bond_inputs(
    client: httpx.Client, *, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    as_of_date = now.astimezone(WARSAW).date()
    current_month = as_of_date.strftime("%Y-%m")
    errors: dict[str, str] = {}
    sources: dict[str, Any] = {
        "official_base": OFFICIAL_BASE,
        "community_commit": COMMUNITY_COMMIT,
        "community_url": COMMUNITY_CACHE_URL,
        "nbp_ref_url": NBP_REF_URL,
        "cpi_url": GUS_CPI_URL,
        "fetched_at": now.isoformat(timespec="seconds"),
        "official_sha256": {},
        "errors": errors,
    }

    nbp_ref: dict[str, Any] | None = None
    try:
        xml_text = _fetch_text(client, NBP_REF_URL)
        sources["nbp_ref_sha256"] = _sha256_text(xml_text)
        nbp_ref = parse_nbp_ref(xml_text)
    except BondFetchError as exc:
        errors["nbp_ref"] = str(exc)

    cpi: dict[str, Any] | None = None
    try:
        csv_text = _fetch_text(client, GUS_CPI_URL, encoding="cp1250")
        sources["cpi_sha256"] = _sha256_text(csv_text)
        cpi = parse_gus_cpi(csv_text)
    except BondFetchError as exc:
        errors["cpi"] = str(exc)

    community: dict[str, dict[str, Any]] = {}
    try:
        cache_text = _fetch_text(client, COMMUNITY_CACHE_URL)
        sources["community_sha256"] = _sha256_text(cache_text)
        community = parse_community_cache(cache_text)
    except BondFetchError as exc:
        errors["community"] = str(exc)

    official: dict[str, dict[str, Any] | None] = {}
    for type_code in TYPES:
        url = OFFICIAL_BASE + OFFICIAL_SLUGS[type_code]
        try:
            html = _fetch_text(client, url)
            sources["official_sha256"][type_code] = _sha256_text(html)
            official[type_code] = parse_official_offer(
                html, type_code, now=as_of_date
            )
        except BondFetchError as exc:
            official[type_code] = None
            errors[f"official_{type_code}"] = str(exc)

    types: dict[str, Any] = {}
    for type_code in TYPES:
        off = official.get(type_code)
        if off is not None:
            code = off.get("code")
            comm = community.get(code) if code else None
            category = off.get("category") or TYPE_DEFAULT_CATEGORY[type_code]
            first_rate = off.get("first_rate")
            margin = off.get("margin")
            if category == "fixed":
                margin = None
            elif margin is None and comm is not None:
                margin = _num_str(comm.get("marza"))
            official_fee = off.get("early_redemption_fee")
            fee = official_fee
            if fee is None and comm is not None:
                fee = _num_str(comm.get("oplata"))
            conflicts: list[str] = []
            if comm is not None:
                comm_r1 = _dec(comm.get("r1"))
                official_r1 = _dec(first_rate)
                if comm_r1 is not None and official_r1 is not None and comm_r1 != official_r1:
                    conflicts.append("first_rate")
                if category != "fixed":
                    comm_margin = _dec(comm.get("marza"))
                    official_margin = _dec(margin)
                    if (
                        comm_margin is not None
                        and official_margin is not None
                        and comm_margin != official_margin
                    ):
                        conflicts.append("margin")
                sale = off.get("sale_window")
                comm_month = str(comm.get("sprzedaz") or "")
                if sale and comm_month and sale["start"][:7] != comm_month:
                    conflicts.append("sale_month")
                comm_fee = _dec(comm.get("oplata"))
                official_fee_num = _dec(official_fee)
                if (
                    comm_fee is not None
                    and official_fee_num is not None
                    and comm_fee != official_fee_num
                ):
                    conflicts.append("early_redemption_fee")
            types[type_code] = {
                "code": code,
                "category": category,
                "first_rate": first_rate,
                "margin": margin,
                "early_redemption_fee": fee,
                "sale_window": off.get("sale_window"),
                "maturity_date": off.get("maturity_date"),
                "tenor_months": off.get("tenor_months"),
                "source": "official+community" if comm is not None else "official",
                "conflicts": conflicts,
            }
            continue
        fallback = _community_fallback_entry(
            community, type_code, current_month, as_of_date
        )
        if fallback is not None:
            types[type_code] = fallback
        else:
            types[type_code] = {
                "code": None,
                "category": None,
                "first_rate": None,
                "margin": None,
                "early_redemption_fee": None,
                "sale_window": None,
                "maturity_date": None,
                "tenor_months": None,
                "source": "unavailable",
                "conflicts": [],
            }

    months = [
        str(entry["sale_window"]["start"])[:7]
        for entry in types.values()
        if entry.get("sale_window")
    ]
    if months:
        counts = Counter(months)
        max_count = max(counts.values())
        if counts.get(current_month, 0) == max_count:
            offer_month = current_month
        else:
            offer_month = max(m for m, c in counts.items() if c == max_count)
    else:
        offer_month = current_month
    return {
        "offer_month": offer_month,
        "nbp_ref": nbp_ref,
        "cpi": cpi,
        "types": types,
        "sources": sources,
    }


def run_bond_note(
    conn: sqlite3.Connection,
    *,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> JobOutcome:
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    own_client = client is None
    http = client or httpx.Client(
        timeout=30.0,
        headers=HTTP_HEADERS,
        follow_redirects=True,
    )
    try:
        inputs = build_bond_inputs(http, now=now)
    finally:
        if own_client:
            http.close()
    payload = evaluate_bond_note(inputs, now=now)
    stored = {"stored": False, "changed": False}
    if not payload.get("suppressed"):
        stored = store_bond_note(conn, payload, now=now)
    states: dict[str, int] = {}
    for row in payload.get("rows") or []:
        states[row["state"]] = states.get(row["state"], 0) + 1
    errors = sorted((inputs.get("sources", {}).get("errors") or {}).keys())
    counts = {
        "offer_month": payload.get("offer_month"),
        "rows": len(payload.get("rows") or []),
        "states": states,
        "suppressed": bool(payload.get("suppressed")),
        "reason_code": payload.get("reason_code"),
        "content_hash": payload.get("content_hash"),
        "stored": stored["stored"],
        "changed": stored["changed"],
        "source_errors": errors,
    }
    if payload.get("suppressed"):
        status = "partial"
    elif states.get("insufficient_data", 0) > 0:
        status = "partial"
    else:
        status = "ok"
    return JobOutcome(counts=counts, status=status)


def bond_note_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: fetch sources and store the monthly bond note."""
    return run_bond_note(conn)
