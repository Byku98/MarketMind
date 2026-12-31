"""Snapshot unrealized P/L engine (Phase 3.5, #32) — investor-approved model.

Scope v1: unrealized P/L on the latest myfund holdings snapshot per wallet
only. Realized P/L is intentionally ``null`` (``no_transaction_ledger``;
deferred to Phase 6.6/#63). Cost basis comes from the verified myfund
snapshot fields (``wartoscZakupu`` / units x ``cenaZakupu``), prices from
same-date GPW close -> same-day myfund snapshot valuation (bonds/foreign/
unknown) -> prior GPW close within 4 days (flagged), and NBP FX on or before
the price date within 4 days. Missing/stale/conflicting data yields explicit
``null`` + issue codes and coverage counts; nothing is silently zeroed or
estimated. Base currency is PLN; non-PLN portfolio base is marked unsupported.
Tier is owner-assigned only (portfolios.tier); NULL goes to ``unassigned``.

All money is exact Decimal arithmetic serialized as decimal strings; ratios
are rounded only at presentation (6 dp). No buy/sell suggestions live here.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

WARSAW = ZoneInfo("Europe/Warsaw")
PRICE_FRESHNESS_DAYS = 4
SNAPSHOT_FRESHNESS_DAYS = 1
BASE_CURRENCY = "PLN"
TIERS = ("long", "savings", "unassigned")
_RATIO_QUANT = Decimal("0.000001")


def _dec(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    text = (
        str(value)
        .replace("&nbsp;", "")
        .replace("\u00a0", "")
        .replace("\u202f", "")
        .strip()
        .replace(" ", "")
        .replace("\u2212", "-")
    )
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


def _s(value: Decimal | None) -> str | None:
    if value is None:
        return None
    normalized = value.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def _ratio(value: Decimal | None) -> str | None:
    if value is None:
        return None
    q = value.quantize(_RATIO_QUANT, rounding=ROUND_HALF_UP)
    normalized = q.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _parse_json(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        data = json.loads(value)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _load_symbols(
    conn: sqlite3.Connection,
) -> tuple[dict[str, sqlite3.Row], dict[str, sqlite3.Row]]:
    canonical: dict[str, sqlite3.Row] = {}
    for row in conn.execute(
        """
        SELECT ticker, exchange, name, asset_class, currency
        FROM symbols
        WHERE active = 1
        ORDER BY CASE WHEN exchange = 'GPW' THEN 0 ELSE 1 END, id
        """
    ).fetchall():
        canonical.setdefault(str(row["ticker"]).strip().upper(), row)
    mapped: dict[str, sqlite3.Row] = {}
    for row in conn.execute(
        """
        SELECT m.source_symbol, s.ticker, s.exchange, s.name, s.asset_class, s.currency
        FROM symbol_mappings AS m
        JOIN symbols AS s ON s.id = m.symbol_id
        WHERE m.source = 'myfund' AND m.active = 1 AND s.active = 1
        ORDER BY m.id
        """
    ).fetchall():
        mapped.setdefault(str(row["source_symbol"]).strip().upper(), row)
    return canonical, mapped


def _resolve_gpw_symbol(
    ticker: str,
    canonical: dict[str, sqlite3.Row],
    mapped: dict[str, sqlite3.Row],
) -> sqlite3.Row | None:
    key = ticker.strip().upper()
    if key in mapped:
        return mapped[key]
    if key in canonical and str(canonical[key]["exchange"]).upper() == "GPW":
        return canonical[key]
    return None


def _gpw_prices(
    conn: sqlite3.Connection, symbol: sqlite3.Row, as_of: date
) -> tuple[sqlite3.Row | None, sqlite3.Row | None]:
    ticker = symbol["ticker"]
    exchange = symbol["exchange"]
    exact = conn.execute(
        """
        SELECT date, close FROM prices
        WHERE ticker = ? AND exchange = ? AND source = 'gpw_xls' AND date = ?
        """,
        (ticker, exchange, as_of.isoformat()),
    ).fetchone()
    latest = conn.execute(
        """
        SELECT date, close FROM prices
        WHERE ticker = ? AND exchange = ? AND source = 'gpw_xls' AND date <= ?
        ORDER BY date DESC LIMIT 1
        """,
        (ticker, exchange, as_of.isoformat()),
    ).fetchone()
    return exact, latest


def _myfund_valuation(
    fields: dict[str, Any], units: Decimal
) -> tuple[Decimal | None, list[str]]:
    issues: list[str] = []
    close_wal = _dec(fields.get("closeWaloru"))
    value_total = _dec(fields.get("wartoscWaloru"))
    if close_wal is None:
        return None, ["myfund_valuation_ambiguous"]
    if close_wal <= 0:
        return None, ["invalid_price"]
    if value_total is not None:
        expected = units * close_wal
        tolerance = max(Decimal("0.01"), abs(value_total) * Decimal("0.0001"))
        if abs(value_total - expected) > tolerance:
            return None, ["myfund_valuation_conflict"]
    return close_wal, issues


def _resolve_price(
    conn: sqlite3.Connection,
    *,
    symbol: sqlite3.Row | None,
    as_of: date,
    fields: dict[str, Any],
    units: Decimal,
) -> tuple[Decimal | None, str | None, str | None, list[str]]:
    issues: list[str] = []
    exact = latest = None
    if symbol is not None:
        exact, latest = _gpw_prices(conn, symbol, as_of)
    myfund_price, myfund_issues = _myfund_valuation(fields, units)

    if exact is not None:
        close = _dec(exact["close"])
        if close is None or close <= 0:
            return None, None, None, ["invalid_price"]
        if myfund_price is not None and abs(close - myfund_price) > max(
            Decimal("0.01"), abs(close) * Decimal("0.001")
        ):
            issues.append("source_conflict")
        if "myfund_valuation_conflict" in myfund_issues:
            issues.append("myfund_valuation_conflict")
        return close, "gpw_close", str(exact["date"]), issues
    if myfund_price is not None:
        return myfund_price, "myfund_snapshot", as_of.isoformat(), myfund_issues
    if latest is not None:
        price_date = _parse_date(latest["date"])
        close = _dec(latest["close"])
        if price_date is None or close is None or close <= 0:
            return None, None, None, ["invalid_price"]
        if (as_of - price_date).days <= PRICE_FRESHNESS_DAYS:
            if "myfund_valuation_conflict" in myfund_issues:
                issues.append("myfund_valuation_conflict")
            issues.append("prior_close")
            return close, "gpw_prior_close", price_date.isoformat(), issues
        issues.extend(myfund_issues)
        issues.append("stale_price")
        return None, None, None, issues
    issues.extend(myfund_issues)
    issues.append("price_missing")
    return None, None, None, issues


def _resolve_fx(
    conn: sqlite3.Connection,
    *,
    currency: str | None,
    valuation_date: date | None,
) -> tuple[Decimal | None, str | None, list[str]]:
    if currency is None:
        return None, None, []
    if currency == "PLN":
        if valuation_date is None:
            return None, None, ["fx_date_missing"]
        return Decimal(1), valuation_date.isoformat(), []
    if valuation_date is None:
        return None, None, ["fx_missing"]
    row = conn.execute(
        """
        SELECT date, rate FROM fx_rates
        WHERE base = ? AND quote = 'PLN' AND source = 'nbp' AND date <= ?
        ORDER BY date DESC LIMIT 1
        """,
        (currency, valuation_date.isoformat()),
    ).fetchone()
    if row is None:
        return None, None, ["fx_missing"]
    fx_date = _parse_date(row["date"])
    rate = _dec(row["rate"])
    if fx_date is None or rate is None or rate <= 0:
        return None, None, ["fx_missing"]
    if (valuation_date - fx_date).days > PRICE_FRESHNESS_DAYS:
        return None, fx_date.isoformat(), ["fx_stale"]
    return rate, fx_date.isoformat(), []


def _tier_bucket(tier: str | None) -> str:
    return tier if tier in {"long", "savings"} else "unassigned"


def _instrument_kind(
    symbol: sqlite3.Row | None, fields: dict[str, Any]
) -> str:
    if symbol is not None:
        klass = str(symbol["asset_class"] or "").lower()
        if klass == "bond":
            return "bond"
        if klass == "etf":
            return "etf"
    typ = str(fields.get("typ") or "").lower()
    if "obligac" in typ or str(fields.get("tickerClear", "")).upper().startswith(
        ("OSP_", "EDO")
    ):
        return "bond"
    if "etf" in typ or "etc" in typ:
        return "etf"
    return "other"


def compute_pl_report(
    conn: sqlite3.Connection,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute the investor-approved snapshot unrealized P/L report."""
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    today_warsaw = now.astimezone(WARSAW).date()
    canonical, mapped = _load_symbols(conn)
    rows = conn.execute(
        """
        SELECT p.id AS portfolio_id, p.name AS wallet_name, p.tier, p.base_currency,
               h.as_of, h.ticker, h.units, h.avg_cost, h.currency, h.raw_json
        FROM portfolios AS p
        JOIN holdings AS h ON h.portfolio_id = p.id
        WHERE p.source = 'myfund'
          AND h.as_of = (
              SELECT MAX(h2.as_of) FROM holdings AS h2
              WHERE h2.portfolio_id = p.id
          )
        ORDER BY p.name ASC, h.ticker ASC, h.id ASC
        """
    ).fetchall()

    positions: list[dict[str, Any]] = []
    snapshot_dates: set[str] = set()
    for row in rows:
        fields = _parse_json(row["raw_json"])
        as_of = _parse_date(row["as_of"])
        as_of_iso = as_of.isoformat() if as_of else None
        issues: list[str] = []
        if as_of_iso:
            snapshot_dates.add(as_of_iso)
        else:
            issues.append("invalid_as_of")
        if as_of is not None and (today_warsaw - as_of).days > SNAPSHOT_FRESHNESS_DAYS:
            issues.append("snapshot_stale")
        tier_bucket = _tier_bucket(row["tier"])
        wallet_name = str(row["wallet_name"])
        ticker = str(row["ticker"])
        base_currency = str(row["base_currency"] or "").strip().upper()
        base_ok = base_currency == BASE_CURRENCY
        if not base_ok:
            issues.append("unsupported_base_currency")

        raw_currency = str(fields.get("walutaWaloru") or "").strip().upper()
        col_currency = str(row["currency"] or "").strip().upper()
        if raw_currency and col_currency and raw_currency != col_currency:
            issues.append("currency_conflict")
            issues.append("cost_currency_unknown")
            currency: str | None = None
        else:
            currency = raw_currency or col_currency or None

        units = _dec(fields.get("liczbaJednostek", row["units"]))
        avg_cost = _dec(fields.get("cenaZakupu", row["avg_cost"]))
        if units is None:
            issues.append("missing_units")
        elif units < 0:
            issues.append("negative_units")
        elif units == 0:
            issues.append("zero_units")

        symbol = None
        if units is not None and units > 0:
            symbol = _resolve_gpw_symbol(ticker, canonical, mapped)
            symbol_currency = (
                str(symbol["currency"] or "").strip().upper() if symbol is not None else ""
            )
            if currency is not None and symbol_currency and symbol_currency != currency:
                issues.append("currency_conflict")
                issues.append("cost_currency_unknown")
                currency = None
        if currency is None and "cost_currency_unknown" not in issues:
            issues.append("currency_missing")
            issues.append("cost_currency_unknown")

        cost_basis: Decimal | None = None
        cost_source: str | None = None
        cost_alternatives: dict[str, str] | None = None
        if units is not None and units > 0:
            wartosc_zakupu = _dec(fields.get("wartoscZakupu"))
            cost_from_avg: Decimal | None = None
            if avg_cost is not None:
                if avg_cost <= 0:
                    issues.append("avg_cost_non_positive")
                else:
                    cost_from_avg = units * avg_cost
            if wartosc_zakupu is not None:
                if wartosc_zakupu <= 0:
                    issues.append("cost_non_positive")
                    if cost_from_avg is not None:
                        cost_alternatives = {
                            "myfund_wartoscZakupu": _s(wartosc_zakupu) or "",
                            "units_x_avg_cost": _s(cost_from_avg) or "",
                        }
                elif cost_from_avg is not None:
                    tolerance = max(Decimal("0.01"), units * Decimal("0.005"))
                    if abs(wartosc_zakupu - cost_from_avg) > tolerance:
                        issues.append("cost_conflict")
                        cost_alternatives = {
                            "myfund_wartoscZakupu": _s(wartosc_zakupu) or "",
                            "units_x_avg_cost": _s(cost_from_avg) or "",
                        }
                    else:
                        cost_basis, cost_source = wartosc_zakupu, "myfund_wartoscZakupu"
                else:
                    cost_basis, cost_source = wartosc_zakupu, "myfund_wartoscZakupu"
            elif cost_from_avg is not None:
                cost_basis, cost_source = cost_from_avg, "units_x_avg_cost"
            else:
                issues.append("cost_missing")

        price: Decimal | None = None
        price_source: str | None = None
        price_date: str | None = None
        if units is not None and units > 0 and as_of is not None:
            price, price_source, price_date, price_issues = _resolve_price(
                conn, symbol=symbol, as_of=as_of, fields=fields, units=units
            )
            issues.extend(price_issues)

        value_native = (
            units * price
            if (units is not None and units > 0 and price is not None)
            else None
        )
        fx_rate: Decimal | None = None
        fx_date: str | None = None
        if price_date is not None and currency is not None:
            fx_rate, fx_date, fx_issues = _resolve_fx(
                conn, currency=currency, valuation_date=_parse_date(price_date)
            )
            issues.extend(fx_issues)

        currency_known = currency is not None and "cost_currency_unknown" not in issues
        unrealized_native: Decimal | None = None
        if (
            value_native is not None
            and cost_basis is not None
            and currency_known
            and "cost_conflict" not in issues
        ):
            unrealized_native = value_native - cost_basis
        pl_pct: Decimal | None = None
        if (
            unrealized_native is not None
            and cost_basis is not None
            and cost_basis > 0
        ):
            pl_pct = unrealized_native / cost_basis

        value_pln = (
            value_native * fx_rate
            if value_native is not None and fx_rate is not None and base_ok
            else None
        )
        unrealized_pln = (
            unrealized_native * fx_rate
            if unrealized_native is not None and fx_rate is not None and base_ok
            else None
        )
        value_complete = value_pln is not None
        pnl_complete = value_complete and unrealized_pln is not None
        kind = _instrument_kind(symbol, fields)
        if currency == BASE_CURRENCY and base_ok:
            total_return_pln = unrealized_native
            total_return_reason = None
        else:
            total_return_pln = None
            total_return_reason = (
                "no_lot_fx_history"
                if currency is not None and currency != BASE_CURRENCY
                else None
            )

        positions.append(
            {
                "portfolio_id": int(row["portfolio_id"]),
                "wallet_name": wallet_name,
                "tier": row["tier"] if row["tier"] in {"long", "savings"} else None,
                "tier_bucket": tier_bucket,
                "as_of": as_of_iso,
                "ticker": ticker,
                "instrument_kind": kind,
                "valuation_kind": "valuation_change" if kind == "bond" else "unrealized",
                "currency": currency,
                "units": _s(units),
                "avg_cost": _s(avg_cost),
                "cost_basis_native": _s(cost_basis),
                "cost_basis_source": cost_source,
                "cost_basis_alternatives": cost_alternatives,
                "price": _s(price),
                "price_date": price_date,
                "price_source": price_source,
                "value_native": _s(value_native),
                "fx_rate": _s(fx_rate),
                "fx_date": fx_date,
                "value_pln": _s(value_pln),
                "unrealized_pl_native": _s(unrealized_native),
                "unrealized_pl_pct": _ratio(pl_pct),
                "unrealized_pl_pln_current_fx": _s(unrealized_pln),
                "unrealized_pl_pln_total_return": _s(total_return_pln),
                "total_return_pln_reason": total_return_reason,
                "value_complete": value_complete,
                "pnl_complete": pnl_complete,
                "issues": sorted(set(issues)),
            }
        )

    tier_blocks: dict[str, Any] = {}
    for tier in TIERS:
        tier_positions = [p for p in positions if p["tier_bucket"] == tier]
        value_covered = [p for p in tier_positions if p["value_complete"]]
        pnl_covered = [p for p in tier_positions if p["pnl_complete"]]
        market_value = sum(
            (
                Decimal(p["value_pln"])
                for p in value_covered
                if p["value_pln"] is not None
            ),
            Decimal(0),
        )
        pnl_covered_market_value = sum(
            (
                Decimal(p["value_pln"])
                for p in pnl_covered
                if p["value_pln"] is not None
            ),
            Decimal(0),
        )
        cost_pln = sum(
            (
                Decimal(p["cost_basis_native"]) * Decimal(p["fx_rate"])
                for p in pnl_covered
                if p["cost_basis_native"] is not None and p["fx_rate"] is not None
            ),
            Decimal(0),
        )
        pnl_pln = sum(
            (
                Decimal(p["unrealized_pl_pln_current_fx"])
                for p in pnl_covered
                if p["unrealized_pl_pln_current_fx"] is not None
            ),
            Decimal(0),
        )
        excluded = [
            {
                "wallet_name": p["wallet_name"],
                "ticker": p["ticker"],
                "issues": p["issues"],
            }
            for p in tier_positions
            if not (p["value_complete"] and p["pnl_complete"])
        ]
        aggregated: dict[tuple[str, str], dict[str, Any]] = defaultdict(
            lambda: {"units": Decimal(0), "cost": Decimal(0), "count": 0}
        )
        for p in tier_positions:
            if (
                not p["pnl_complete"]
                or p["units"] is None
                or p["cost_basis_native"] is None
                or p["currency"] is None
            ):
                continue
            key = (str(p["ticker"]), str(p["currency"]))
            aggregated[key]["units"] += Decimal(p["units"])
            aggregated[key]["cost"] += Decimal(p["cost_basis_native"])
            aggregated[key]["count"] += 1
        aggregated_list = []
        for (ticker, currency), data in sorted(aggregated.items()):
            units_sum = data["units"]
            avg_weighted = data["cost"] / units_sum if units_sum > 0 else None
            aggregated_list.append(
                {
                    "ticker": ticker,
                    "currency": currency,
                    "positions": data["count"],
                    "units": _s(units_sum),
                    "cost_basis_native": _s(data["cost"]),
                    "weighted_avg_cost": _ratio(avg_weighted),
                }
            )
        tier_blocks[tier] = {
            "tier": tier,
            "positions_total": len(tier_positions),
            "value_covered_positions": len(value_covered),
            "pnl_covered_positions": len(pnl_covered),
            "market_value_pln_covered": _s(market_value),
            "pnl_covered_market_value_pln": _s(pnl_covered_market_value)
            if pnl_covered
            else None,
            "cost_basis_pln_covered": _s(cost_pln) if pnl_covered else None,
            "unrealized_pl_pln_covered": _s(pnl_pln) if pnl_covered else None,
            "unrealized_pl_pct_covered": _ratio(pnl_pln / cost_pln)
            if cost_pln > 0
            else None,
            "coverage_warning": bool(excluded)
            or len(value_covered) != len(tier_positions)
            or len(pnl_covered) != len(tier_positions),
            "positions_excluded": excluded,
            "aggregated_positions": aggregated_list,
        }

    as_of_top = (
        max(snapshot_dates) if snapshot_dates else today_warsaw.isoformat()
    )
    stale_snapshots = any("snapshot_stale" in p["issues"] for p in positions)
    warnings = [
        f"Unrealized P/L — informational, as of {as_of_top}.",
        "Securities only; excludes cash, liabilities, dividends, interest, fees, "
        "taxes, and FX effects on invested cost.",
        "Realized P/L not available — no transaction ledger.",
        "Cost basis: myfund snapshot; fee treatment not verified.",
        "Tier owner-assigned; unassigned positions are excluded from tier totals.",
        "Pre-tax; not investment or tax advice. Wrapper tax treatment not assessed.",
        "Price-date FX P/L is a translation of local-currency P/L, excluding FX "
        "gain/loss on invested capital.",
        "Bond provider valuations are labelled as valuation changes, not capital gains.",
    ]
    if stale_snapshots:
        warnings.append(
            "Myfund holdings snapshot is older than expected; P/L may be stale."
        )
    return {
        "as_of": as_of_top,
        "base_currency": BASE_CURRENCY,
        "snapshot_stale": stale_snapshots,
        "realized": {
            "status": "not_computed",
            "reason": "no_transaction_ledger",
            "value": None,
        },
        "warnings": warnings,
        "tiers": tier_blocks,
        "positions": positions,
    }
