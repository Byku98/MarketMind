"""Investor-approved P/L model guards (Phase 3.5, #32).

Covers the mandatory test list from the investor review: exact cost/price/FX
rules, missing/stale data coverage, bond and unknown-symbol handling, tier
assignment, duplicate aggregation, current-FX honesty, and the explicit
no-ledger realized-P/L rule.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from app.briefing import composer
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.portfolio.format import format_pl_report
from app.portfolio.pl import _dec, compute_pl_report


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "pl.db")
    apply_migrations(conn)
    return conn


def _report(conn, now: datetime | None = None):
    return compute_pl_report(
        conn, now=now or datetime(2026, 12, 31, 23, 0, tzinfo=UTC)
    )


def _portfolio(
    conn,
    name: str = "Wallet",
    *,
    tier: str | None = "long",
    base_currency: str = "PLN",
    source: str = "myfund",
    external_id: str | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO portfolios (source, external_id, name, tier, base_currency) "
        "VALUES (?, ?, ?, ?, ?)",
        (source, external_id or name, name, tier, base_currency),
    )
    conn.commit()
    return int(cur.lastrowid)


def _holding(
    conn,
    portfolio_id: int,
    ticker: str,
    *,
    units: str = "10",
    avg_cost: str | None = "100",
    currency: str = "PLN",
    as_of: str = "2026-12-31",
    typ: str = "Akcje",
    raw_values: dict | None = None,
) -> None:
    raw = {
        "tickerClear": ticker,
        "liczbaJednostek": units,
        "cenaZakupu": avg_cost,
        "walutaWaloru": currency,
        "typ": typ,
    }
    if raw_values:
        raw.update(raw_values)
    conn.execute(
        "INSERT INTO holdings "
        "(portfolio_id, ticker, units, avg_cost, currency, as_of, raw_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            portfolio_id,
            ticker,
            units,
            avg_cost,
            currency,
            as_of,
            json.dumps(raw),
        ),
    )
    conn.commit()


def _symbol(
    conn,
    ticker: str,
    *,
    exchange: str = "GPW",
    asset_class: str = "stock",
    currency: str = "PLN",
) -> int:
    cur = conn.execute(
        "INSERT INTO symbols (ticker, exchange, name, asset_class, currency) "
        "VALUES (?, ?, ?, ?, ?)",
        (ticker, exchange, ticker, asset_class, currency),
    )
    conn.commit()
    return int(cur.lastrowid)


def _price(
    conn,
    ticker: str,
    *,
    close: str,
    date: str = "2026-12-31",
    exchange: str = "GPW",
    currency: str = "PLN",
    source: str = "gpw_xls",
) -> None:
    conn.execute(
        "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (ticker, exchange, date, close, currency, source),
    )
    conn.commit()


def _fx(conn, base: str, date: str, rate: str) -> None:
    conn.execute(
        "INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?, ?, 'PLN', ?, 'nbp')",
        (date, base, rate),
    )
    conn.commit()


def test_pln_gain_and_loss_tier_percentage_from_summed_cost(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn, "Long", tier="long")
        _symbol(conn, "GAIN")
        _price(conn, "GAIN", close="110")
        _holding(
            conn,
            pid,
            "GAIN",
            units="10",
            avg_cost="100",
            raw_values={"wartoscZakupu": "1000", "zysk": "9999"},
        )
        _symbol(conn, "LOSS")
        _price(conn, "LOSS", close="90")
        _holding(
            conn,
            pid,
            "LOSS",
            units="5",
            avg_cost="100",
            raw_values={"wartoscZakupu": "500"},
        )

        report = _report(conn)
        by_ticker = {p["ticker"]: p for p in report["positions"]}
        gain = by_ticker["GAIN"]
        assert gain["cost_basis_native"] == "1000"
        assert gain["cost_basis_source"] == "myfund_wartoscZakupu"
        assert gain["value_pln"] == "1100"
        assert gain["unrealized_pl_native"] == "100"
        assert gain["unrealized_pl_pct"] == "0.1"
        assert gain["unrealized_pl_pln_current_fx"] == "100"
        assert gain["unrealized_pl_pln_total_return"] == "100"
        assert gain["price_source"] == "gpw_close"
        assert gain["issues"] == []

        loss = by_ticker["LOSS"]
        assert loss["unrealized_pl_native"] == "-50"
        assert loss["unrealized_pl_pct"] == "-0.1"

        tier = report["tiers"]["long"]
        assert tier["positions_total"] == 2
        assert tier["value_covered_positions"] == 2
        assert tier["pnl_covered_positions"] == 2
        assert tier["market_value_pln_covered"] == "1550"
        assert tier["cost_basis_pln_covered"] == "1500"
        assert tier["unrealized_pl_pln_covered"] == "50"
        # Summed cost/value => 50/1500 = 3.3333%, not average of 10% and -10%.
        assert tier["unrealized_pl_pct_covered"] == "0.033333"
        assert tier["coverage_warning"] is False
        assert tier["positions_excluded"] == []

        # Raw zysk never becomes realized P/L; it is explicitly not computed.
        assert report["realized"] == {
            "status": "not_computed",
            "reason": "no_transaction_ledger",
            "value": None,
        }
        assert all("zysk" not in str(p) for p in report["positions"])
    finally:
        conn.close()


def test_zero_negative_units_and_non_positive_avg_cost(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        _symbol(conn, "ZERO")
        _price(conn, "ZERO", close="100")
        _holding(conn, pid, "ZERO", units="0", avg_cost="100")
        _symbol(conn, "NEG")
        _price(conn, "NEG", close="100")
        _holding(conn, pid, "NEG", units="-2", avg_cost="100")
        _symbol(conn, "NOPCT")
        _price(conn, "NOPCT", close="110")
        _holding(
            conn,
            pid,
            "NOPCT",
            units="10",
            avg_cost="0",
            raw_values={"cenaZakupu": "0"},
        )
        report = _report(conn)
        positions = {p["ticker"]: p for p in report["positions"]}
        assert "zero_units" in positions["ZERO"]["issues"]
        assert positions["ZERO"]["value_pln"] is None
        assert positions["ZERO"]["unrealized_pl_pct"] is None
        assert "negative_units" in positions["NEG"]["issues"]
        assert positions["NEG"]["value_pln"] is None
        no_pct = positions["NOPCT"]
        assert "avg_cost_non_positive" in no_pct["issues"]
        assert "cost_missing" in no_pct["issues"]
        assert no_pct["value_pln"] == "1100"
        assert no_pct["cost_basis_native"] is None
        assert no_pct["unrealized_pl_native"] is None
        assert no_pct["unrealized_pl_pct"] is None
        assert no_pct["pnl_complete"] is False
        tier = report["tiers"]["long"]
        assert tier["value_covered_positions"] == 1
        assert tier["pnl_covered_positions"] == 0
        assert tier["coverage_warning"] is True
    finally:
        conn.close()


def test_missing_cost_keeps_market_value_but_withholds_pnl(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        _symbol(conn, "NOCOST")
        _price(conn, "NOCOST", close="110")
        _holding(conn, pid, "NOCOST", units="10", avg_cost=None)
        _symbol(conn, "WITHCOST")
        _price(conn, "WITHCOST", close="110")
        _holding(
            conn,
            pid,
            "WITHCOST",
            units="10",
            avg_cost="100",
            raw_values={"wartoscZakupu": "1000"},
        )
        report = _report(conn)
        positions = {p["ticker"]: p for p in report["positions"]}
        pos = positions["NOCOST"]
        assert "cost_missing" in pos["issues"]
        assert pos["cost_basis_native"] is None
        assert pos["value_pln"] == "1100"
        assert pos["value_complete"] is True
        assert pos["pnl_complete"] is False
        assert pos["unrealized_pl_native"] is None
        tier = report["tiers"]["long"]
        assert tier["market_value_pln_covered"] == "2200"
        assert tier["pnl_covered_market_value_pln"] == "1100"
        assert tier["cost_basis_pln_covered"] == "1000"
        assert tier["unrealized_pl_pln_covered"] == "100"
        assert tier["unrealized_pl_pct_covered"] == "0.1"
        assert tier["value_covered_positions"] == 2
        assert tier["pnl_covered_positions"] == 1
        assert tier["coverage_warning"] is True
        assert tier["positions_excluded"][0]["ticker"] == "NOCOST"

        text = format_pl_report(report, language="en", detail=True)
        # Displayed P/L-covered subtotal reconciles: 1100 - 1000 = 100.
        assert "value 1100 PLN, cost 1000 PLN, P/L 100 PLN (10.00%)" in text
        # The NOCOST position's known value is still shown in detail.
        assert "NOCOST" in text
        assert "value 1100 PLN; P/L unavailable" in text
    finally:
        conn.close()


def test_missing_price_drops_coverage_and_stale_price_excluded(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        _holding(conn, pid, "UNKNOWN")
        _symbol(conn, "STALE")
        _price(conn, "STALE", close="100", date="2026-12-20")
        _holding(conn, pid, "STALE")
        report = _report(conn)
        positions = {p["ticker"]: p for p in report["positions"]}
        assert "price_missing" in positions["UNKNOWN"]["issues"]
        assert positions["UNKNOWN"]["value_pln"] is None
        assert "stale_price" in positions["STALE"]["issues"]
        assert positions["STALE"]["price"] is None
        assert positions["STALE"]["value_pln"] is None
        tier = report["tiers"]["long"]
        assert tier["value_covered_positions"] == 0
        assert tier["market_value_pln_covered"] == "0"
        assert tier["coverage_warning"] is True
        assert len(tier["positions_excluded"]) == 2
    finally:
        conn.close()


def test_prior_close_within_window_and_weekend_fx_rule(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        _symbol(conn, "USDX", currency="USD")
        _price(conn, "USDX", close="100", date="2026-12-29", currency="USD")
        _holding(conn, pid, "USDX", units="10", avg_cost="90", currency="USD")
        # Price date is 2026-12-29; rates after that must be ignored.
        _fx(conn, "USD", "2026-12-27", "3.9")
        _fx(conn, "USD", "2026-12-28", "4.0")
        _fx(conn, "USD", "2026-12-31", "4.5")
        report = _report(conn)
        pos = report["positions"][0]
        assert pos["price_source"] == "gpw_prior_close"
        assert "prior_close" in pos["issues"]
        assert pos["price"] == "100"
        assert pos["price_date"] == "2026-12-29"
        assert pos["fx_rate"] == "4"
        assert pos["fx_date"] == "2026-12-28"
        assert pos["value_native"] == "1000"
        assert pos["value_pln"] == "4000"
        assert pos["unrealized_pl_native"] == "100"
        assert pos["unrealized_pl_pln_current_fx"] == "400"
        # FX gain on invested capital unknown; true base total return is null.
        assert pos["unrealized_pl_pln_total_return"] is None
        assert pos["total_return_pln_reason"] == "no_lot_fx_history"
        assert report["realized"]["value"] is None
    finally:
        conn.close()


def test_missing_and_stale_fx_never_fall_back_to_one(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        _symbol(conn, "MISSFX", currency="GBP")
        _price(conn, "MISSFX", close="100", currency="GBP")
        _holding(conn, pid, "MISSFX", currency="GBP")
        _symbol(conn, "STALEFX", currency="EUR")
        _price(conn, "STALEFX", close="100", currency="EUR")
        _holding(conn, pid, "STALEFX", currency="EUR")
        _fx(conn, "EUR", "2026-12-20", "4.2")  # stale for 2026-12-31
        report = _report(conn)
        positions = {p["ticker"]: p for p in report["positions"]}
        missing = positions["MISSFX"]
        assert "fx_missing" in missing["issues"]
        assert missing["fx_rate"] is None
        assert missing["value_pln"] is None
        assert missing["unrealized_pl_pln_current_fx"] is None
        stale = positions["STALEFX"]
        assert "fx_stale" in stale["issues"]
        assert stale["fx_rate"] is None
        assert stale["fx_date"] == "2026-12-20"
        assert stale["value_pln"] is None
        assert stale["value_complete"] is False
    finally:
        conn.close()


def test_cost_conflict_withholds_pnl_and_shows_both_figures(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        _symbol(conn, "CONFLICT")
        _price(conn, "CONFLICT", close="110")
        _holding(
            conn,
            pid,
            "CONFLICT",
            units="10",
            avg_cost="100",
            raw_values={"wartoscZakupu": "1200"},
        )
        report = _report(conn)
        pos = report["positions"][0]
        assert "cost_conflict" in pos["issues"]
        assert pos["cost_basis_native"] is None
        assert pos["cost_basis_alternatives"] == {
            "myfund_wartoscZakupu": "1200",
            "units_x_avg_cost": "1000",
        }
        assert pos["value_pln"] == "1100"
        assert pos["value_complete"] is True
        assert pos["pnl_complete"] is False
        assert pos["unrealized_pl_native"] is None
    finally:
        conn.close()


def test_duplicate_tickers_across_wallets_and_tiers_aggregate_correctly(tmp_path):
    conn = _conn(tmp_path)
    try:
        long_a = _portfolio(conn, "Long A", tier="long")
        long_b = _portfolio(conn, "Long B", tier="long")
        savings = _portfolio(conn, "Savings", tier="savings")
        _symbol(conn, "DUP")
        _price(conn, "DUP", close="110")
        _holding(conn, long_a, "DUP", units="10", avg_cost="100")
        _holding(conn, long_b, "DUP", units="5", avg_cost="120")
        _holding(conn, savings, "DUP", units="2", avg_cost="90")

        report = _report(conn)
        long_positions = [p for p in report["positions"] if p["tier_bucket"] == "long"]
        assert len(long_positions) == 2  # per-wallet rows, not deduplicated
        long_tier = report["tiers"]["long"]
        assert long_tier["positions_total"] == 2
        assert long_tier["market_value_pln_covered"] == "1650"
        assert long_tier["cost_basis_pln_covered"] == "1600"
        assert long_tier["unrealized_pl_pln_covered"] == "50"
        assert long_tier["unrealized_pl_pct_covered"] == "0.03125"
        agg = long_tier["aggregated_positions"]
        assert len(agg) == 1
        assert agg[0]["positions"] == 2
        assert agg[0]["units"] == "15"
        assert agg[0]["cost_basis_native"] == "1600"
        assert agg[0]["weighted_avg_cost"] == "106.666667"

        savings_positions = [
            p for p in report["positions"] if p["tier_bucket"] == "savings"
        ]
        assert len(savings_positions) == 1
        savings_tier = report["tiers"]["savings"]
        assert savings_tier["positions_total"] == 1
        assert savings_tier["market_value_pln_covered"] == "220"
    finally:
        conn.close()


def test_null_tier_goes_to_unassigned_not_long_or_savings(tmp_path):
    conn = _conn(tmp_path)
    try:
        unassigned = _portfolio(conn, "Owner-curated later", tier=None)
        _symbol(conn, "PKO")
        _price(conn, "PKO", close="110")
        _holding(conn, unassigned, "PKO")
        report = _report(conn)
        pos = report["positions"][0]
        assert pos["tier"] is None
        assert pos["tier_bucket"] == "unassigned"
        assert report["tiers"]["long"]["positions_total"] == 0
        assert report["tiers"]["savings"]["positions_total"] == 0
        unassigned_block = report["tiers"]["unassigned"]
        assert unassigned_block["positions_total"] == 1
        assert unassigned_block["market_value_pln_covered"] == "1100"
        assert any("unassigned" in w.lower() for w in report["warnings"])
    finally:
        conn.close()


def test_bond_uses_verified_myfund_valuation_and_flags_ambiguity(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        _holding(
            conn,
            pid,
            "OSP_EDO0436",
            units="10",
            avg_cost="100",
            typ="Obligacje skarbowe",
            raw_values={"closeWaloru": "105", "wartoscWaloru": "1050"},
        )
        _holding(
            conn,
            pid,
            "OSP_BAD",
            units="10",
            avg_cost="100",
            typ="Obligacje skarbowe",
            raw_values={"wartoscWaloru": "9999"},  # closeWaloru missing
        )
        _holding(
            conn,
            pid,
            "OSP_CONFLICT",
            units="10",
            avg_cost="100",
            typ="Obligacje skarbowe",
            raw_values={"closeWaloru": "105", "wartoscWaloru": "9999"},
        )
        report = _report(conn)
        positions = {p["ticker"]: p for p in report["positions"]}
        bond = positions["OSP_EDO0436"]
        assert bond["instrument_kind"] == "bond"
        assert bond["valuation_kind"] == "valuation_change"
        assert bond["price_source"] == "myfund_snapshot"
        assert bond["price"] == "105"
        assert bond["value_pln"] == "1050"
        assert bond["unrealized_pl_native"] == "50"
        assert bond["pnl_complete"] is True

        bad = positions["OSP_BAD"]
        assert bad["value_pln"] is None
        assert "myfund_valuation_ambiguous" in bad["issues"]
        conflict = positions["OSP_CONFLICT"]
        assert conflict["value_pln"] is None
        assert "myfund_valuation_conflict" in conflict["issues"]
        assert any("valuation change" in w.lower() for w in report["warnings"])
    finally:
        conn.close()


def test_unknown_symbol_uses_same_day_myfund_valuation_or_incomplete(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        _holding(
            conn,
            pid,
            "UNKNOWN_FUND",
            units="10",
            avg_cost="100",
            raw_values={"closeWaloru": "120", "wartoscWaloru": "1200"},
        )
        _holding(conn, pid, "UNKNOWN_NODATA", units="10", avg_cost="100")
        report = _report(conn)
        positions = {p["ticker"]: p for p in report["positions"]}
        ok = positions["UNKNOWN_FUND"]
        assert ok["price_source"] == "myfund_snapshot"
        assert ok["price"] == "120"
        assert ok["value_pln"] == "1200"
        assert ok["unrealized_pl_native"] == "200"
        assert ok["pnl_complete"] is True
        missing = positions["UNKNOWN_NODATA"]
        assert missing["value_pln"] is None
        assert "price_missing" in missing["issues"]
        assert missing["pnl_complete"] is False
    finally:
        conn.close()


def test_blank_currency_and_non_pln_base_are_explicit(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn, "PLN wallet")
        _symbol(conn, "NOCUR")
        _price(conn, "NOCUR", close="100")
        _holding(conn, pid, "NOCUR", currency="", raw_values={"walutaWaloru": ""})
        usd_wallet = _portfolio(conn, "USD wallet", base_currency="USD")
        _symbol(conn, "USDBASE")
        _price(conn, "USDBASE", close="100")
        _holding(conn, usd_wallet, "USDBASE", currency="PLN")
        report = _report(conn)
        positions = {p["ticker"]: p for p in report["positions"]}
        no_cur = positions["NOCUR"]
        assert no_cur["currency"] is None
        assert "currency_missing" in no_cur["issues"]
        assert "cost_currency_unknown" in no_cur["issues"]
        assert no_cur["value_pln"] is None
        assert no_cur["unrealized_pl_native"] is None
        usd = positions["USDBASE"]
        assert "unsupported_base_currency" in usd["issues"]
        assert usd["value_pln"] is None
        assert usd["unrealized_pl_pln_current_fx"] is None
    finally:
        conn.close()


def test_gpw_exact_wins_conflict_flagged_and_latest_snapshot_only(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        _symbol(conn, "CONF")
        _price(conn, "CONF", close="110")
        _holding(
            conn,
            pid,
            "CONF",
            units="10",
            avg_cost="100",
            raw_values={"closeWaloru": "120", "wartoscWaloru": "1200"},
        )
        # Older snapshot must be ignored; only latest as_of per portfolio.
        _holding(
            conn,
            pid,
            "OLD",
            units="99",
            avg_cost="1",
            as_of="2026-12-30",
            raw_values={"closeWaloru": "1", "wartoscWaloru": "99"},
        )
        _symbol(conn, "OLD")
        _price(conn, "OLD", close="2", date="2026-12-30")
        report = _report(conn)
        positions = {p["ticker"]: p for p in report["positions"]}
        assert set(positions) == {"CONF"}
        conf = positions["CONF"]
        assert conf["price_source"] == "gpw_close"
        assert conf["price"] == "110"
        assert "source_conflict" in conf["issues"]
        assert conf["value_pln"] == "1100"
    finally:
        conn.close()


def test_currency_conflict_and_other_explicit_issue_paths(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        _symbol(conn, "CURCONFLICT", currency="PLN")
        _price(conn, "CURCONFLICT", close="110")
        # raw currency says USD, holdings column says PLN, symbol says PLN
        _holding(
            conn,
            pid,
            "CURCONFLICT",
            currency="PLN",
            raw_values={"walutaWaloru": "USD"},
        )
        _symbol(conn, "SYMCONFLICT", currency="USD")
        _price(conn, "SYMCONFLICT", close="110", currency="USD")
        _holding(conn, pid, "SYMCONFLICT", currency="PLN")
        _symbol(conn, "BADCOST", currency="PLN")
        _price(conn, "BADCOST", close="110")
        _holding(
            conn,
            pid,
            "BADCOST",
            units="10",
            avg_cost="100",
            raw_values={"wartoscZakupu": "0"},
        )
        report = _report(conn)
        positions = {p["ticker"]: p for p in report["positions"]}
        raw_conflict = positions["CURCONFLICT"]
        assert "currency_conflict" in raw_conflict["issues"]
        assert "cost_currency_unknown" in raw_conflict["issues"]
        assert raw_conflict["currency"] is None
        assert raw_conflict["value_pln"] is None
        assert raw_conflict["unrealized_pl_native"] is None
        sym_conflict = positions["SYMCONFLICT"]
        assert "currency_conflict" in sym_conflict["issues"]
        assert "cost_currency_unknown" in sym_conflict["issues"]
        assert sym_conflict["value_pln"] is None
        bad_cost = positions["BADCOST"]
        assert "cost_non_positive" in bad_cost["issues"]
        assert bad_cost["cost_basis_native"] is None
        assert bad_cost["cost_basis_alternatives"] == {
            "myfund_wartoscZakupu": "0",
            "units_x_avg_cost": "1000",
        }
        assert bad_cost["value_pln"] == "1100"
        assert bad_cost["unrealized_pl_native"] is None
    finally:
        conn.close()


def test_unsupported_base_tiers_excluded_and_dec_formats(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn, "USD wallet", base_currency="USD", tier="long")
        _symbol(conn, "USDBASE")
        _price(conn, "USDBASE", close="100")
        _holding(conn, pid, "USDBASE", currency="PLN")
        report = _report(conn)
        tier = report["tiers"]["long"]
        assert tier["positions_total"] == 1
        assert tier["value_covered_positions"] == 0
        assert tier["pnl_covered_positions"] == 0
        assert tier["market_value_pln_covered"] == "0"
        assert tier["pnl_covered_market_value_pln"] is None
        assert tier["coverage_warning"] is True
        assert tier["positions_excluded"][0]["issues"] == ["unsupported_base_currency"]
        text = format_pl_report(report, language="en", detail=True)
        assert "USDBASE" in text
        assert "no base-currency conversion" in text
        assert "value 100 PLN; P/L" not in text

        assert _dec("1 234,56") == Decimal("1234.56")
        assert _dec("1.234,56") == Decimal("1234.56")
        assert _dec("1,234.56") == Decimal("1234.56")
    finally:
        conn.close()


def test_invalid_as_of_stale_snapshot_and_gpw_myfund_conflict(tmp_path):
    conn = _conn(tmp_path)
    try:
        bad_pid = _portfolio(conn, "Bad date wallet")
        _holding(conn, bad_pid, "BADDATE", as_of="not-a-date")
        stale_pid = _portfolio(conn, "Stale wallet")
        _holding(
            conn,
            stale_pid,
            "STALESNAP",
            as_of="2026-12-29",
            raw_values={"closeWaloru": "110", "wartoscWaloru": "1100"},
        )
        conf_pid = _portfolio(conn, "Conflict wallet")
        _symbol(conn, "MYCONF")
        _price(conn, "MYCONF", close="110")
        _holding(
            conn,
            conf_pid,
            "MYCONF",
            raw_values={"closeWaloru": "105", "wartoscWaloru": "9999"},
        )
        report = _report(conn)
        positions = {p["ticker"]: p for p in report["positions"]}
        bad_date = positions["BADDATE"]
        assert "invalid_as_of" in bad_date["issues"]
        assert bad_date["value_pln"] is None

        stale = positions["STALESNAP"]
        assert "snapshot_stale" in stale["issues"]
        assert stale["value_pln"] == "1100"
        assert report["snapshot_stale"] is True
        assert any("older than expected" in w for w in report["warnings"])
        text = format_pl_report(report, language="en", detail=True)
        assert "Portfolio snapshot is older than expected" in text

        conf = positions["MYCONF"]
        assert conf["price_source"] == "gpw_close"
        assert "myfund_valuation_conflict" in conf["issues"]
        assert conf["value_pln"] == "1100"

        # Fresh snapshot (same day / previous day) is not stale.
        fresh = _report(
            conn, now=datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
        )
        fresh_positions = {p["ticker"]: p for p in fresh["positions"]}
        assert "snapshot_stale" not in fresh_positions["STALESNAP"]["issues"]
        assert fresh["snapshot_stale"] is False
    finally:
        conn.close()


def test_pl_format_and_composer_purchased_daily_sections(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn, "Long wallet", tier="long")
        _symbol(conn, "PKO")
        _price(conn, "PKO", close="110")
        _holding(conn, pid, "PKO", raw_values={"zysk": "12345"})
        _symbol(conn, "USDX", currency="USD")
        _price(conn, "USDX", close="100", currency="USD")
        _holding(conn, pid, "USDX", units="10", avg_cost="90", currency="USD")
        _fx(conn, "USD", "2026-12-31", "4.0")
        _holding(
            conn,
            pid,
            "OSP_EDO0436",
            units="10",
            avg_cost="100",
            typ="Obligacje skarbowe",
            raw_values={"closeWaloru": "105", "wartoscWaloru": "1050"},
        )
        report = _report(conn)
        for language, tokens in {
            "en": ("Portfolio P/L", "Realized P/L: not available", "price-date FX"),
            "pl": ("Wyniki portfela", "P/L zrealizowany: brak danych", "z dnia wyceny"),
        }.items():
            text = format_pl_report(report, language=language, detail=True)
            for token in tokens:
                assert token in text
            assert "12345" not in text
            assert "valuation change" in text or "zmianę wyceny" in text

        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        pl_outcome = composer.compose_briefing(
            conn, day=date(2026, 12, 31), now=now, language="pl"
        )
        assert pl_outcome.status == "ok"
        rows = {
            r["channel"]: r
            for r in conn.execute("SELECT * FROM briefings WHERE date = '2026-12-31'").fetchall()
        }
        assert rows["purchased"]["status"] == "composed"
        purchased = json.loads(rows["purchased"]["payload_json"])
        assert "Wyniki portfela" in purchased["text"]
        assert "P/L zrealizowany: brak danych" in purchased["text"]
        assert "Do przeglądu — to nie jest rekomendacja" in purchased["text"]
        assert "Notatki przeglądowe" in purchased["text"]
        assert "#33" not in purchased["text"] and "Phase" not in purchased["text"]
        assert rows["daily"]["status"] == "composed"
        daily = json.loads(rows["daily"]["payload_json"])
        assert any(section["title"] == "Wyniki portfela (P/L)" for section in daily["sections"])
        assert "P/L zrealizowany: brak danych" in daily["text"]

        en_outcome = composer.compose_briefing(
            conn, day=date(2026, 12, 30), now=now, language="en"
        )
        assert en_outcome.status == "ok"
        en_purchased = conn.execute(
            "SELECT payload_json FROM briefings WHERE date='2026-12-30' AND channel='purchased'"
        ).fetchone()["payload_json"]
        assert "Portfolio P/L" in en_purchased
        assert "Realized P/L: not available" in en_purchased
    finally:
        conn.close()


def test_myfund_symbol_mapping_resolves_gpw_price(tmp_path):
    conn = _conn(tmp_path)
    try:
        pid = _portfolio(conn)
        symbol_id = _symbol(conn, "PKO", exchange="GPW")
        conn.execute(
            "INSERT INTO symbol_mappings "
            "(symbol_id, source, source_symbol, source_exchange, active, updated_at) "
            "VALUES (?, 'myfund', 'PKO_PL', '', 1, '2026-12-31T00:00:00+00:00')",
            (symbol_id,),
        )
        conn.commit()
        _price(conn, "PKO", close="110")
        _holding(conn, pid, "PKO_PL")
        report = _report(conn)
        pos = report["positions"][0]
        assert pos["price_source"] == "gpw_close"
        assert pos["price"] == "110"
        assert pos["value_pln"] == "1100"
    finally:
        conn.close()
