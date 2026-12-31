"""Treasury savings bond screening note (Phase 3.7, #34).

Investor-approved framing: deterministic three-state screening note, never a
literal buy/no-buy directive. Uses first-period rate, margin, early-redemption
fee and sale window from the official offer pages with the pinned community
parameter feed as cross-check/fallback, plus NBP reference rate and GUS CPI
yoy. No yield/secondary-market fabrication; no LLM; all arithmetic Decimal.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import sqlite3
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

WARSAW = ZoneInfo("Europe/Warsaw")
SCHEMA_VERSION = 1
ENGINE_VERSION = "bond-note-1.0"

# Investor gate required to change any of these thresholds.
MIN_SPREAD_PP = Decimal("0.25")
MIN_MARGIN_PP = Decimal("0.50")
LOCKED_FEE_PLN = Decimal("50.00")
LOCKED_FEE_MAX_MONTHS = 6
CPI_MAX_AGE_MONTHS = 2

TYPES = ("EDO", "COI", "ROS", "ROD", "TOS", "OTS", "ROR", "DOR")
TYPE_DEFAULT_CATEGORY = {
    "EDO": "inflation_linked",
    "COI": "inflation_linked",
    "ROS": "inflation_linked",
    "ROD": "inflation_linked",
    "ROR": "ref_linked",
    "DOR": "ref_linked",
    "TOS": "fixed",
    "OTS": "fixed",
}
CATEGORY_LABELS = {
    "fixed": {"en": "fixed", "pl": "stałe"},
    "inflation_linked": {
        "en": "inflation-linked (CPI yoy + margin after first period)",
        "pl": "indeksowane inflacją (CPI r/r + marża po pierwszym okresie)",
    },
    "ref_linked": {
        "en": "NBP reference-rate linked (NBP ref + margin after first period)",
        "pl": "powiązane ze stopą referencyjną NBP (stopa NBP + marża po pierwszym okresie)",
    },
}
STATE_LABELS = {
    "review_candidate": {
        "en": "Review candidate (first-period data)",
        "pl": "Kandydat do przeglądu (dane pierwszego okresu)",
    },
    "no_clear_case": {
        "en": "No clear case on current first-period data",
        "pl": "Brak wyraźnej przesłanki na podstawie bieżącego okresu",
    },
    "insufficient_data": {"en": "Insufficient data", "pl": "Za mało danych"},
}
FIELD_LABELS = {
    "code": {"en": "series code", "pl": "kod serii"},
    "category": {"en": "bond type", "pl": "typ obligacji"},
    "first_period_rate": {
        "en": "first-period rate",
        "pl": "oprocentowanie pierwszego okresu",
    },
    "margin": {"en": "margin after first period", "pl": "marża po pierwszym okresie"},
    "early_redemption_fee": {
        "en": "early-redemption fee",
        "pl": "opłata za wcześniejszy wykup",
    },
    "sale_window": {"en": "sale window", "pl": "okno oferty"},
}
CONFLICT_LABELS = {
    "first_rate": {
        "en": "first-period rate differs between official page and community feed",
        "pl": "oprocentowanie pierwszego okresu różni się między stroną oficjalną a feedem społeczności",
    },
    "margin": {
        "en": "margin differs between official page and community feed",
        "pl": "marża różni się między stroną oficjalną a feedem społeczności",
    },
    "sale_month": {
        "en": "sale month differs between official page and community feed",
        "pl": "miesiąc oferty różni się między stroną oficjalną a feedem społeczności",
    },
    "early_redemption_fee": {
        "en": "early-redemption fee differs between official page and community feed",
        "pl": "opłata za wcześniejszy wykup różni się między stroną oficjalną a feedem społeczności",
    },
}
DISCLAIMER = {
    "en": (
        "Informational only; not investment or tax advice. First-period rate is "
        "known; later periods depend on future CPI or the NBP reference rate and "
        "are not projected. Retail bonds have no secondary-market price — early "
        "redemption is a fixed fee. Interest may be taxed (rules not assessed here)."
    ),
    "pl": (
        "Informacja wyłącznie informacyjna; to nie porada inwestycyjna ani "
        "podatkowa. Oprocentowanie pierwszego okresu jest znane; kolejne okresy "
        "zależą od przyszłego CPI lub stopy referencyjnej NBP i nie są "
        "przewidywane. Obligacje detaliczne nie mają ceny rynku wtórnego — "
        "wcześniejszy wykup to stała opłata. Odsetki mogą być opodatkowane "
        "(zasady nie są tu oceniane)."
    ),
}


class BondNoteSuppressed(Exception):
    """Whole note suppressed (no evaluable rows / stale offer)."""


def _dec(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace(" ", "").replace("\u00a0", "")
    if not text:
        return None
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _fmt2(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")


def _signed(value: Decimal | None) -> str | None:
    if value is None:
        return None
    q = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{q:+.2f}"


def _parse_iso_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _add_months(day: date, months: int) -> date:
    year = day.year + (day.month - 1 + months) // 12
    month = (day.month - 1 + months) % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def _month_age(month_str: str, as_of: date) -> int | None:
    try:
        year_s, month_s = month_str.split("-")
        year, month = int(year_s), int(month_s)
    except (ValueError, AttributeError):
        return None
    if not (1 <= month <= 12):
        return None
    return (as_of.year - year) * 12 + (as_of.month - month)


def _canonical_types(types: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for type_code in TYPES:
        entry = types.get(type_code) or {}
        out[type_code] = {
            "code": entry.get("code"),
            "category": entry.get("category"),
            "first_rate": _fmt2(_dec(entry.get("first_rate"))),
            "margin": _fmt2(_dec(entry.get("margin"))),
            "early_redemption_fee": _fmt2(
                _dec(entry.get("early_redemption_fee"))
            ),
            "sale_window": entry.get("sale_window"),
            "tenor_months": entry.get("tenor_months"),
            "maturity_date": entry.get("maturity_date"),
            "source": entry.get("source"),
            "conflicts": sorted(set(entry.get("conflicts") or [])),
        }
    return out


def _content_hash(inputs: dict[str, Any]) -> str:
    nbp = inputs.get("nbp_ref") or {}
    cpi = inputs.get("cpi") or {}
    canonical = {
        "offer_month": inputs.get("offer_month"),
        "nbp_ref": {
            "value": _fmt2(_dec(nbp.get("value"))),
            "effective_date": nbp.get("effective_date"),
            "publication_date": nbp.get("publication_date"),
        },
        "cpi": {
            "yoy": _fmt2(_dec(cpi.get("yoy"))),
            "month": cpi.get("month"),
        },
        "types": _canonical_types(inputs.get("types") or {}),
    }
    raw = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _downside(
    category: str, fee: Decimal | None
) -> dict[str, str]:
    fee_en = f"{_fmt2(fee)} PLN" if fee is not None else "unknown"
    fee_pl = f"{_fmt2(fee)} PLN" if fee is not None else "nieznana"
    if category == "inflation_linked":
        return {
            "en": (
                "After the first period the rate resets to CPI yoy + margin; if "
                "inflation falls, later interest falls with it (margin is the "
                f"floor). Early redemption costs {fee_en} per 100 PLN."
            ),
            "pl": (
                "Po pierwszym okresie oprocentowanie zmienia się na CPI r/r + "
                "marża; jeśli inflacja spadnie, późniejsze odsetki również "
                "spadną (marża jest podłogą). Wcześniejszy wykup kosztuje "
                f"{fee_pl} na 100 PLN."
            ),
        }
    if category == "ref_linked":
        return {
            "en": (
                "After the first period the rate resets to NBP reference rate + "
                "margin; rate cuts reduce later interest (margin is the floor). "
                f"Early redemption costs {fee_en} per 100 PLN."
            ),
            "pl": (
                "Po pierwszym okresie oprocentowanie zmienia się na stopę "
                "referencyjną NBP + marża; obniżki stóp zmniejszają późniejsze "
                "odsetki (marża jest podłogą). Wcześniejszy wykup kosztuje "
                f"{fee_pl} na 100 PLN."
            ),
        }
    return {
        "en": (
            "Fixed only for the stated first period/tenor; reinvestment rate at "
            f"maturity is unknown. Early redemption costs {fee_en} per 100 PLN."
        ),
        "pl": (
            "Stałe tylko na wskazany pierwszy okres/tenor; oprocentowanie "
            "ponownego ulokowania w terminie wykupu jest nieznane. Wcześniejszy "
            f"wykup kosztuje {fee_pl} na 100 PLN."
        ),
    }


def _row_rationale(
    *,
    state: str,
    reason: str | None,
    category: str,
    first_rate: Decimal | None,
    margin: Decimal | None,
    margin_applicable: bool,
    fee: Decimal | None,
    sale_window: tuple[date, date] | None,
    maturity: date | None,
    as_of: date,
    spread_ref: Decimal | None,
    spread_cpi: Decimal | None,
    benchmark_spread: Decimal | None,
    cpi_status: str,
    cpi_month: str | None,
    missing_fields: list[str],
    conflicts: list[str],
    margin_ok: bool | None,
    spread_ok: bool | None,
) -> dict[str, str]:
    if state == "insufficient_data":
        if reason == "missing_fields":
            fields_en = ", ".join(
                FIELD_LABELS.get(f, {}).get("en", f) for f in missing_fields
            )
            fields_pl = ", ".join(
                FIELD_LABELS.get(f, {}).get("pl", f) for f in missing_fields
            )
            return {
                "en": f"Insufficient data: missing {fields_en}. No screening state assigned.",
                "pl": f"Za mało danych: brakuje pól: {fields_pl}. Nie przypisano stanu selekcyjnego.",
            }
        if reason == "source_conflict":
            labels_en = ", ".join(
                CONFLICT_LABELS.get(c, {}).get("en", c) for c in conflicts
            )
            labels_pl = ", ".join(
                CONFLICT_LABELS.get(c, {}).get("pl", c) for c in conflicts
            )
            return {
                "en": (
                    f"Insufficient data: official offer page and community feed "
                    f"disagree ({labels_en}); values withheld."
                ),
                "pl": (
                    f"Za mało danych: strona oficjalna i feed społeczności nie "
                    f"są zgodne ({labels_pl}); wartości wstrzymane."
                ),
            }
        if reason == "cpi_missing":
            return {
                "en": "Insufficient data: latest CPI yoy is unavailable for this run.",
                "pl": "Za mało danych: najnowszy CPI r/r jest niedostępny w tym przebiegu.",
            }
        if reason == "cpi_stale":
            return {
                "en": (
                    f"Insufficient data: latest CPI yoy is from {cpi_month}, older "
                    f"than {CPI_MAX_AGE_MONTHS} months for as-of {as_of.isoformat()}."
                ),
                "pl": (
                    f"Za mało danych: najnowszy CPI r/r pochodzi z {cpi_month}, jest "
                    f"starszy niż {CPI_MAX_AGE_MONTHS} miesiące na dzień "
                    f"{as_of.isoformat()}."
                ),
            }
        if reason == "nbp_missing":
            return {
                "en": "Insufficient data: NBP reference rate is unavailable for this run.",
                "pl": "Za mało danych: stopa referencyjna NBP jest niedostępna w tym przebiegu.",
            }
        return {
            "en": "Insufficient data: required inputs are not available.",
            "pl": "Za mało danych: wymagane dane wejściowe są niedostępne.",
        }

    if state == "no_clear_case" and reason == "early_redemption_prohibitive":
        maturity_text_en = maturity.isoformat() if maturity else "unknown"
        maturity_text_pl = maturity.isoformat() if maturity else "nieznany"
        return {
            "en": (
                f"No clear case on current first-period data: early-redemption fee "
                f"{_fmt2(fee)} PLN per 100 PLN is at or above "
                f"{_fmt2(LOCKED_FEE_PLN)} PLN and maturity {maturity_text_en} is "
                f"more than {LOCKED_FEE_MAX_MONTHS} months away or unknown."
            ),
            "pl": (
                f"Brak wyraźnej przesłanki na podstawie bieżącego pierwszego okresu: "
                f"opłata za wcześniejszy wykup {_fmt2(fee)} PLN na 100 PLN jest równa "
                f"lub wyższa niż {_fmt2(LOCKED_FEE_PLN)} PLN, a termin wykupu "
                f"{maturity_text_pl} jest ponad {LOCKED_FEE_MAX_MONTHS} miesięcy "
                f"później lub nieznany."
            ),
        }
    if state == "no_clear_case" and reason == "sale_window_closed":
        start_s = sale_window[0].isoformat() if sale_window else "unknown"
        end_s = sale_window[1].isoformat() if sale_window else "unknown"
        return {
            "en": (
                f"No clear case on current first-period data: sale window "
                f"{start_s}–{end_s} does not include as-of date {as_of.isoformat()}."
            ),
            "pl": (
                f"Brak wyraźnej przesłanki na podstawie bieżącego pierwszego okresu: "
                f"okno oferty {start_s}–{end_s} nie obejmuje dnia "
                f"{as_of.isoformat()}."
            ),
        }

    first_s = _fmt2(first_rate)
    benchmark_value: Decimal | None = None
    if benchmark_spread is not None and first_rate is not None:
        benchmark_value = first_rate - benchmark_spread
    bench_value_s = _fmt2(benchmark_value)
    if category == "inflation_linked":
        bench_name_en = "latest CPI yoy"
        bench_name_pl = "najnowszy CPI r/r"
    else:
        bench_name_en = "NBP reference rate"
        bench_name_pl = "stopa referencyjna NBP"
    if margin_applicable:
        margin_s_en = (
            f"Margin after the first period: {_fmt2(margin)} pp "
            f"(minimum {_fmt2(MIN_MARGIN_PP)} pp)."
        )
        margin_s_pl = (
            f"Marża po pierwszym okresie: {_fmt2(margin)} pp "
            f"(minimum {_fmt2(MIN_MARGIN_PP)} pp)."
        )
    else:
        margin_s_en = "Fixed rate for the stated period; margin after the first period is not applicable."
        margin_s_pl = "Oprocentowanie stałe na wskazany okres; marża po pierwszym okresie nie dotyczy."

    spread_s = _signed(benchmark_spread)
    if state == "review_candidate":
        return {
            "en": (
                f"Review candidate on current first-period data only. First-period "
                f"rate {first_s}% vs {bench_name_en} {bench_value_s}% = {spread_s} pp "
                f"(minimum +{_fmt2(MIN_SPREAD_PP)} pp). {margin_s_en} Later periods "
                "reset and are not projected; this is scoped to the first period only."
            ),
            "pl": (
                f"Kandydat do przeglądu wyłącznie na podstawie bieżącego pierwszego "
                f"okresu. Oprocentowanie pierwszego okresu {first_s}% wobec "
                f"{bench_name_pl} {bench_value_s}% = {spread_s} pp (minimum "
                f"+{_fmt2(MIN_SPREAD_PP)} pp). {margin_s_pl} Kolejne okresy są "
                "zmieniane i nie są przewidywane; ocena dotyczy tylko pierwszego okresu."
            ),
        }
    failing_en: list[str] = []
    failing_pl: list[str] = []
    if spread_ok is False:
        failing_en.append(
            f"spread {spread_s} pp is below the minimum +{_fmt2(MIN_SPREAD_PP)} pp"
        )
        failing_pl.append(
            f"różnica {spread_s} pp jest poniżej minimum +{_fmt2(MIN_SPREAD_PP)} pp"
        )
    if margin_applicable and margin_ok is False:
        failing_en.append(
            f"margin after the first period {_fmt2(margin)} pp is below the "
            f"minimum {_fmt2(MIN_MARGIN_PP)} pp"
        )
        failing_pl.append(
            f"marża po pierwszym okresie {_fmt2(margin)} pp jest poniżej minimum "
            f"{_fmt2(MIN_MARGIN_PP)} pp"
        )
    fail_en = "; ".join(failing_en) if failing_en else "one or more checks did not pass"
    fail_pl = "; ".join(failing_pl) if failing_pl else "jedno lub więcej kryteriów nie zostało spełnionych"
    return {
        "en": (
            f"No clear case on current first-period data. First-period rate "
            f"{first_s}% vs {bench_name_en} {bench_value_s}% = {spread_s} pp "
            f"(minimum +{_fmt2(MIN_SPREAD_PP)} pp). {margin_s_en} Failing check(s): "
            f"{fail_en}. This is scoped to the first period only."
        ),
        "pl": (
            f"Brak wyraźnej przesłanki na podstawie bieżącego pierwszego okresu. "
            f"Oprocentowanie pierwszego okresu {first_s}% wobec {bench_name_pl} "
            f"{bench_value_s}% = {spread_s} pp (minimum +{_fmt2(MIN_SPREAD_PP)} pp). "
            f"{margin_s_pl} Niespełnione kryteria: {fail_pl}. Ocena dotyczy tylko "
            "pierwszego okresu."
        ),
    }


def evaluate_bond_note(
    inputs: dict[str, Any], *, now: datetime | None = None
) -> dict[str, Any]:
    """Evaluate a full bond screening payload from normalized inputs."""
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    as_of = now.astimezone(WARSAW).date()
    current_month = as_of.strftime("%Y-%m")
    offer_month = str(inputs.get("offer_month") or "")
    content_hash = _content_hash(inputs)
    source_info = dict(inputs.get("sources") or {})

    def _suppressed(reason_code: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "engine_version": ENGINE_VERSION,
            "as_of": as_of.isoformat(),
            "offer_month": offer_month,
            "suppressed": True,
            "reason_code": reason_code,
            "content_hash": content_hash,
            "sources": source_info,
            "market": {
                "nbp_ref": inputs.get("nbp_ref"),
                "cpi": inputs.get("cpi"),
            },
            "rows": rows,
            "rendered": {"en": "", "pl": ""},
            "disclaimer": DISCLAIMER,
        }

    if offer_month != current_month:
        return _suppressed("offer_stale", [])

    nbp_raw = inputs.get("nbp_ref") or {}
    nbp_value = _dec(nbp_raw.get("value"))
    if nbp_value is not None and nbp_value <= 0:
        nbp_value = None

    cpi_raw = inputs.get("cpi") or {}
    cpi_value = _dec(cpi_raw.get("yoy"))
    cpi_month = str(cpi_raw.get("month") or "") or None
    if cpi_month is None or cpi_value is None:
        cpi_status = "missing"
        cpi_value = None
    else:
        age = _month_age(cpi_month, as_of)
        if age is None or age < 0 or age > CPI_MAX_AGE_MONTHS:
            cpi_status = "stale"
        else:
            cpi_status = "ok"

    rows: list[dict[str, Any]] = []
    types = inputs.get("types") or {}
    for type_code in TYPES:
        entry = dict(types.get(type_code) or {})
        code = entry.get("code")
        raw_category = entry.get("category")
        category = str(raw_category) if raw_category in CATEGORY_LABELS else None
        first_rate = _dec(entry.get("first_rate"))
        margin = _dec(entry.get("margin"))
        fee = _dec(entry.get("early_redemption_fee"))
        sale_raw = entry.get("sale_window") or {}
        sale_start = _parse_iso_date(sale_raw.get("start"))
        sale_end = _parse_iso_date(sale_raw.get("end"))
        maturity = _parse_iso_date(entry.get("maturity_date"))
        conflicts = sorted(set(entry.get("conflicts") or []))
        source = str(entry.get("source") or "unavailable")
        tenor_months = entry.get("tenor_months")

        margin_applicable = category in {"inflation_linked", "ref_linked"}
        missing_fields: list[str] = []
        if not code:
            missing_fields.append("code")
        if category is None:
            missing_fields.append("category")
        if first_rate is None:
            missing_fields.append("first_period_rate")
        if fee is None:
            missing_fields.append("early_redemption_fee")
        if sale_start is None or sale_end is None:
            missing_fields.append("sale_window")
        if margin_applicable and margin is None:
            missing_fields.append("margin")

        spread_ref = (
            first_rate - nbp_value
            if first_rate is not None and nbp_value is not None
            else None
        )
        spread_cpi = (
            first_rate - cpi_value
            if first_rate is not None and cpi_value is not None and cpi_status == "ok"
            else None
        )
        if category == "inflation_linked":
            benchmark_spread = spread_cpi
        else:
            benchmark_spread = spread_ref

        state = "insufficient_data"
        reason: str | None = None
        margin_ok: bool | None = None
        spread_ok: bool | None = None
        sale_status = "unknown"
        if sale_start is not None and sale_end is not None:
            sale_status = (
                "open" if sale_start <= as_of <= sale_end else "closed"
            )

        if missing_fields:
            state, reason = "insufficient_data", "missing_fields"
        elif conflicts:
            state, reason = "insufficient_data", "source_conflict"
        elif category == "inflation_linked" and cpi_status != "ok":
            state = "insufficient_data"
            reason = "cpi_missing" if cpi_status == "missing" else "cpi_stale"
        elif category in {"fixed", "ref_linked"} and nbp_value is None:
            state, reason = "insufficient_data", "nbp_missing"
        else:
            assert category is not None
            assert first_rate is not None
            assert fee is not None
            assert sale_start is not None and sale_end is not None
            within_lock_exception = (
                maturity is not None
                and as_of <= maturity <= _add_months(as_of, LOCKED_FEE_MAX_MONTHS)
            )
            if fee >= LOCKED_FEE_PLN and not within_lock_exception:
                state, reason = "no_clear_case", "early_redemption_prohibitive"
            elif not (sale_start <= as_of <= sale_end):
                state, reason = "no_clear_case", "sale_window_closed"
            else:
                spread_ok = (
                    benchmark_spread is not None
                    and benchmark_spread >= MIN_SPREAD_PP
                )
                if margin_applicable:
                    margin_ok = margin is not None and margin >= MIN_MARGIN_PP
                else:
                    margin_ok = True
                if spread_ok and margin_ok:
                    state, reason = "review_candidate", None
                else:
                    state = "no_clear_case"
                    if not spread_ok and margin_applicable and not margin_ok:
                        reason = "spread_and_margin_below_min"
                    elif not spread_ok:
                        reason = "spread_below_min"
                    else:
                        reason = "margin_below_min"

        rationale = _row_rationale(
            state=state,
            reason=reason,
            category=category or "fixed",
            first_rate=first_rate,
            margin=margin if margin_applicable else None,
            margin_applicable=margin_applicable,
            fee=fee,
            sale_window=(
                (sale_start, sale_end)
                if sale_start is not None and sale_end is not None
                else None
            ),
            maturity=maturity,
            as_of=as_of,
            spread_ref=spread_ref,
            spread_cpi=spread_cpi,
            benchmark_spread=benchmark_spread,
            cpi_status=cpi_status,
            cpi_month=cpi_month,
            missing_fields=missing_fields,
            conflicts=conflicts,
            margin_ok=margin_ok if margin_applicable else None,
            spread_ok=spread_ok,
        )
        rows.append(
            {
                "type": type_code,
                "code": code,
                "category": category,
                "category_label": CATEGORY_LABELS.get(category or "", {"en": None, "pl": None}),
                "state": state,
                "state_label": STATE_LABELS[state],
                "reason_code": reason,
                "first_period_rate": _fmt2(first_rate),
                "margin": _fmt2(margin) if margin_applicable else None,
                "early_redemption_fee": _fmt2(fee),
                "sale_window": {
                    "start": sale_start.isoformat() if sale_start else None,
                    "end": sale_end.isoformat() if sale_end else None,
                }
                if sale_start is not None and sale_end is not None
                else None,
                "sale_window_status": sale_status,
                "tenor_months": tenor_months,
                "maturity_date": maturity.isoformat() if maturity else None,
                "spread_ref_pp": _fmt2(spread_ref),
                "spread_cpi_pp": _fmt2(spread_cpi),
                "benchmark_spread_pp": _fmt2(benchmark_spread),
                "margin_meets_min": margin_ok if margin_applicable else None,
                "source": source,
                "missing_fields": missing_fields,
                "conflicts": conflicts,
                "rationale": rationale,
                "downside": _downside(category or "fixed", fee),
            }
        )

    if all(row["state"] == "insufficient_data" for row in rows):
        payload = _suppressed("no_evaluable_rows", rows)
        payload["market"] = {
            "nbp_ref": inputs.get("nbp_ref"),
            "cpi": inputs.get("cpi"),
        }
        return payload

    payload = {
        "schema_version": SCHEMA_VERSION,
        "engine_version": ENGINE_VERSION,
        "as_of": as_of.isoformat(),
        "offer_month": offer_month,
        "suppressed": False,
        "reason_code": None,
        "content_hash": content_hash,
        "sources": source_info,
        "market": {
            "nbp_ref": inputs.get("nbp_ref"),
            "cpi": inputs.get("cpi"),
        },
        "rows": rows,
        "rendered": {
            "en": _render(
                rows=rows,
                offer_month=offer_month,
                as_of=as_of,
                nbp_ref=inputs.get("nbp_ref") or {},
                nbp_value=nbp_value,
                cpi_raw=inputs.get("cpi") or {},
                cpi_value=cpi_value,
                cpi_status=cpi_status,
                sources=source_info,
                language="en",
            ),
            "pl": _render(
                rows=rows,
                offer_month=offer_month,
                as_of=as_of,
                nbp_ref=inputs.get("nbp_ref") or {},
                nbp_value=nbp_value,
                cpi_raw=inputs.get("cpi") or {},
                cpi_value=cpi_value,
                cpi_status=cpi_status,
                sources=source_info,
                language="pl",
            ),
        },
        "disclaimer": DISCLAIMER,
    }
    return payload


def _render(
    *,
    rows: list[dict[str, Any]],
    offer_month: str,
    as_of: date,
    nbp_ref: dict[str, Any],
    nbp_value: Decimal | None,
    cpi_raw: dict[str, Any],
    cpi_value: Decimal | None,
    cpi_status: str,
    sources: dict[str, Any],
    language: str,
) -> str:
    lang = language if language in {"en", "pl"} else "pl"
    if lang == "en":
        lines = [
            f"**Treasury savings bonds — screening note, offer {offer_month}**",
            f"As of {as_of.isoformat()}. Official offer pages (obligacjeskarbowe.pl) + pinned community parameter feed"
            + (
                f" (commit {str(sources.get('community_commit', ''))[:8]})"
                if sources.get("community_commit")
                else ""
            )
            + ".",
        ]
        if nbp_value is not None:
            lines.append(
                f"NBP reference rate, decision {nbp_ref.get('publication_date') or nbp_ref.get('effective_date')}: "
                f"{_fmt2(nbp_value)}% (NBP)."
            )
        else:
            lines.append("NBP reference rate: unavailable for this run.")
        if cpi_value is not None and cpi_status == "ok":
            lines.append(
                f"CPI yoy, {cpi_raw.get('month')}: {_fmt2(cpi_value)}% (GUS)."
            )
        elif cpi_status == "stale":
            lines.append(
                f"CPI yoy: stale (latest {cpi_raw.get('month')}); inflation-linked rows insufficient."
            )
        else:
            lines.append("CPI yoy: unavailable for this run.")
    else:
        lines = [
            f"**Obligacje skarbowe — notatka selekcyjna, oferta {offer_month}**",
            f"Stan na {as_of.isoformat()}. Strony oferty oficjalnej (obligacjeskarbowe.pl) + przypięty feed parametrów społeczności"
            + (
                f" (commit {str(sources.get('community_commit', ''))[:8]})"
                if sources.get("community_commit")
                else ""
            )
            + ".",
        ]
        if nbp_value is not None:
            lines.append(
                f"Stopa referencyjna NBP, decyzja {nbp_ref.get('publication_date') or nbp_ref.get('effective_date')}: "
                f"{_fmt2(nbp_value)}% (NBP)."
            )
        else:
            lines.append("Stopa referencyjna NBP: niedostępna w tym przebiegu.")
        if cpi_value is not None and cpi_status == "ok":
            lines.append(
                f"CPI r/r, {cpi_raw.get('month')}: {_fmt2(cpi_value)}% (GUS)."
            )
        elif cpi_status == "stale":
            lines.append(
                f"CPI r/r: nieaktualny (najnowszy {cpi_raw.get('month')}); wiersze indeksowane inflacją mają za mało danych."
            )
        else:
            lines.append("CPI r/r: niedostępny w tym przebiegu.")

    for row in rows:
        code = row.get("code") or row["type"]
        cat_label = (row.get("category_label") or {}).get(lang) or row.get("category") or "unknown"
        state_label = (row.get("state_label") or {}).get(lang) or row["state"]
        if lang == "en":
            lines.append(f"- **{code}** — {cat_label}: **{state_label}**")
            rate = row["first_period_rate"]
            margin = row["margin"]
            fee = row["early_redemption_fee"]
            window = row["sale_window"]
            tenor = row["tenor_months"]
            lines.append(
                "  First-period rate: "
                + (f"{rate}%" if rate is not None else "n/a")
                + " | margin after first period: "
                + (f"{margin} pp" if margin is not None else "n/a")
                + " | early-redemption fee: "
                + (f"{fee} PLN per 100 PLN" if fee is not None else "n/a")
                + " | sale window: "
                + (f"{window['start']}–{window['end']}" if window else "n/a")
                + " | tenor: "
                + (f"{tenor} months" if tenor is not None else "n/a")
            )
            if row["state"] != "insufficient_data":
                if row["category"] == "inflation_linked":
                    spread_value = row["spread_cpi_pp"]
                    lines.append(
                        "  Spread vs CPI yoy: "
                        + (f"{_signed(_dec(spread_value))} pp" if spread_value is not None else "n/a")
                        + " (first period only)"
                    )
                else:
                    spread_value = row["spread_ref_pp"]
                    lines.append(
                        "  Spread vs NBP ref: "
                        + (f"{_signed(_dec(spread_value))} pp" if spread_value is not None else "n/a")
                        + " (first period only)"
                    )
            lines.append(f"  {row['rationale']['en']}")
            lines.append(f"  Downside: {row['downside']['en']}")
        else:
            lines.append(f"- **{code}** — {cat_label}: **{state_label}**")
            rate = row["first_period_rate"]
            margin = row["margin"]
            fee = row["early_redemption_fee"]
            window = row["sale_window"]
            tenor = row["tenor_months"]
            lines.append(
                "  Oprocentowanie pierwszego okresu: "
                + (f"{rate}%" if rate is not None else "brak")
                + " | marża po pierwszym okresie: "
                + (f"{margin} pp" if margin is not None else "brak")
                + " | opłata za wcześniejszy wykup: "
                + (f"{fee} PLN na 100 PLN" if fee is not None else "brak")
                + " | okno oferty: "
                + (f"{window['start']}–{window['end']}" if window else "brak")
                + " | tenor: "
                + (f"{tenor} miesięcy" if tenor is not None else "brak")
            )
            if row["state"] != "insufficient_data":
                if row["category"] == "inflation_linked":
                    spread_cpi = _signed(_dec(row["spread_cpi_pp"]))
                    lines.append(
                        "  Różnica wobec CPI r/r: "
                        + (f"{spread_cpi} pp" if spread_cpi is not None else "brak")
                        + " (tylko pierwszy okres)"
                    )
                else:
                    spread_ref = _signed(_dec(row["spread_ref_pp"]))
                    lines.append(
                        "  Różnica wobec stopy referencyjnej NBP: "
                        + (f"{spread_ref} pp" if spread_ref is not None else "brak")
                        + " (tylko pierwszy okres)"
                    )
            lines.append(f"  {row['rationale']['pl']}")
            lines.append(f"  Ryzyko: {row['downside']['pl']}")
    lines.append("")
    lines.append(DISCLAIMER[lang])
    return "\n".join(lines).strip()


def store_bond_note(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, bool]:
    """Persist a non-suppressed note; identical same-day input stores once."""
    if payload.get("suppressed"):
        return {"stored": False, "changed": False}
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    as_of = str(payload["as_of"])
    content_hash = str(payload["content_hash"])
    existing = conn.execute(
        "SELECT 1 FROM bond_notes WHERE as_of = ? AND content_hash = ?",
        (as_of, content_hash),
    ).fetchone()
    if existing is not None:
        return {"stored": False, "changed": False}
    latest = conn.execute(
        "SELECT content_hash FROM bond_notes ORDER BY id DESC LIMIT 1"
    ).fetchone()
    changed = latest is None or str(latest["content_hash"]) != content_hash
    conn.execute(
        "INSERT INTO bond_notes (as_of, content_hash, payload_json, created_at) "
        "VALUES (?, ?, ?, ?)",
        (
            as_of,
            content_hash,
            json.dumps(payload, ensure_ascii=False, sort_keys=True),
            now.isoformat(timespec="seconds"),
        ),
    )
    conn.commit()
    return {"stored": True, "changed": changed}


def get_latest_bond_note(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT payload_json FROM bond_notes ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    try:
        data = json.loads(row["payload_json"])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None
