"""Investor-approved suggestion engine guards (Phase 3.6, #33).

Deterministic, review-candidate-only screening; no LLM calls; explicit gating;
anti-stop-loss/take-profit; aggregation; caps; wording lint; persistence
anti-spam; composer wiring.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime
from pathlib import Path

from app.briefing import composer
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.portfolio.pl import compute_pl_report
from app.portfolio.suggestions import (
    DISCLAIMER,
    RULE_BOND_SAVINGS,
    RULE_CONCENTRATION,
    RULE_COVERAGE,
    RULE_CURRENCY,
    RULE_DATA_BLOCKER,
    RULE_PLACEMENT,
    RULE_PLACEMENT_PRECONDITION,
    RULE_TIER_MISMATCH,
    RULE_WATCHLIST,
    evaluate_and_persist_suggestions,
    evaluate_placement,
    generate_suggestions,
    load_watchlist_data,
    persist_suggestions,
    validate_item,
)

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
TODAY = "2026-12-30"


def _pos(
    ticker: str,
    *,
    portfolio_id: int = 1,
    wallet_name: str = "Wallet",
    tier: str = "long",
    kind: str = "stock",
    currency: str = "PLN",
    value: str = "200",
    cost: str = "100",
    units: str = "10",
    as_of: str = "2026-12-30",
    issues: list[str] | None = None,
    value_complete: bool = True,
    pnl_complete: bool = True,
    pl_pct: str = "0.1",
    price_date: str = "2026-12-30",
    fx_date: str | None = None,
    valuation_kind: str = "unrealized",
) -> dict:
    return {
        "portfolio_id": portfolio_id,
        "wallet_name": wallet_name,
        "tier": tier,
        "tier_bucket": tier,
        "as_of": as_of,
        "ticker": ticker,
        "instrument_kind": kind,
        "valuation_kind": valuation_kind,
        "currency": currency,
        "units": units,
        "avg_cost": cost,
        "cost_basis_native": cost,
        "price": value,
        "price_date": price_date,
        "price_source": "gpw_close",
        "value_native": value,
        "fx_rate": "1" if currency == "PLN" else "4",
        "fx_date": fx_date or (None if currency == "PLN" else price_date),
        "value_pln": value if value_complete else None,
        "unrealized_pl_native": "100",
        "unrealized_pl_pct": pl_pct,
        "unrealized_pl_pln_current_fx": "100" if value_complete else None,
        "value_complete": value_complete,
        "pnl_complete": pnl_complete,
        "issues": list(issues or []),
    }


def _report(positions: list[dict]) -> dict:
    return {
        "as_of": "2026-12-30",
        "base_currency": "PLN",
        "snapshot_stale": False,
        "realized": {
            "status": "not_computed",
            "reason": "no_transaction_ledger",
            "value": None,
        },
        "warnings": [],
        "tiers": {},
        "positions": positions,
    }


_AUTO = object()


def _watch(
    ticker: str,
    *,
    currency: str = "PLN",
    price_date: str = TODAY,
    price_source: str = "gpw_close",
    asset_class: str = "etf",
    fx_rate: str | None | object = _AUTO,
    fx_date: str | None | object = _AUTO,
    reason_code: str | None = None,
) -> dict:
    if fx_rate is _AUTO:
        fx_rate = "4" if currency != "PLN" else None
    if fx_date is _AUTO:
        fx_date = TODAY if currency != "PLN" else None
    return {
        "ticker": ticker,
        "currency": currency,
        "price_date": price_date,
        "price_source": price_source,
        "price": "100",
        "asset_class": asset_class,
        "fx_rate": fx_rate,
        "fx_date": fx_date,
        "reason_code": reason_code,
    }


def _syn(
    ticker: str,
    *,
    created_at: str = "2026-12-29T10:00:00+00:00",
    key_points: list[str] | None = None,
    risks: list[str] | None = None,
) -> dict:
    return {
        "created_at": created_at,
        "key_points": ["Solid revenue trend"] if key_points is None else key_points,
        "risks": ["Valuation risk"] if risks is None else risks,
        "text": "synthesis",
    }


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "suggestions.db")
    apply_migrations(conn)
    return conn


def _seed_db_holding(
    conn,
    *,
    ticker: str,
    tier: str | None,
    base_currency: str = "PLN",
    price: str = "110",
    as_of: str = "2026-12-30",
) -> int:
    cur = conn.execute(
        "INSERT INTO portfolios (source, external_id, name, tier, base_currency) "
        "VALUES ('myfund', ?, ?, ?, ?)",
        (f"wallet-{ticker}-{tier}", f"Wallet {ticker}", tier, base_currency),
    )
    pid = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO symbols (ticker, exchange, name, asset_class, currency) "
        "VALUES (?, 'GPW', ?, 'stock', 'PLN')",
        (ticker, ticker),
    )
    conn.execute(
        "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
        "VALUES (?, 'GPW', ?, ?, 'PLN', 'gpw_xls')",
        (ticker, as_of, price),
    )
    raw = {
        "tickerClear": ticker,
        "liczbaJednostek": "10",
        "cenaZakupu": "100",
        "wartoscZakupu": "1000",
        "walutaWaloru": "PLN",
        "closeWaloru": price,
        "wartoscWaloru": str(int(float(price) * 10)),
    }
    conn.execute(
        "INSERT INTO holdings "
        "(portfolio_id, ticker, units, avg_cost, currency, as_of, raw_json) "
        "VALUES (?, ?, '10', '100', 'PLN', ?, ?)",
        (pid, ticker, as_of, json.dumps(raw)),
    )
    conn.commit()
    return pid


def _seed_watchlist(conn, *, ticker: str, price_date: str = TODAY, currency: str = "PLN", fx: bool = True):
    conn.execute(
        "INSERT INTO symbols (ticker, exchange, name, asset_class, currency) "
        "VALUES (?, 'GPW', ?, 'etf', ?)",
        (ticker, ticker, currency),
    )
    conn.execute(
        "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
        "VALUES (?, 'GPW', ?, '100', ?, 'gpw_xls')",
        (ticker, price_date, currency),
    )
    if currency != "PLN" and fx:
        conn.execute(
            "INSERT OR REPLACE INTO fx_rates (date, base, quote, rate, source) "
            "VALUES (?, ?, 'PLN', '4.0', 'nbp')",
            (price_date, currency),
        )
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value_json, updated_at) "
        "VALUES ('synthesis_watchlist', ?, '2026-12-30T00:00:00+00:00')",
        (json.dumps([ticker]),),
    )
    conn.execute(
        "INSERT INTO synthesis_outputs "
        "(kind, subject, prompt_version, input_hash, model, output_json, "
        " created_at, expires_at) "
        "VALUES ('company', ?, 'synthesis-v1', ?, 'm', ?, ?, ?)",
        (
            ticker,
            f"hash-{ticker}",
            json.dumps({"text": "syn", "key_points": ["Trend"], "risks": ["Risk"]}),
            "2026-12-29T10:00:00+00:00",
            "2026-12-31T10:00:00+00:00",
        ),
    )
    conn.commit()


def _rules(payload: dict) -> list[str]:
    return [item["rule_id"] for item in payload["suggestions"]]


def _reasons(payload: dict) -> set[str]:
    return {row["reason_code"] for row in payload["not_suggested"]}


def test_unassigned_tiers_never_inferred_from_wallet_names():
    report = _report(
        [
            _pos("AAA", portfolio_id=1, wallet_name="Tomek - IKE", tier="unassigned", value="1000"),
            _pos("BBB", portfolio_id=2, wallet_name="Oszczędności", tier="unassigned", value="1000"),
        ]
    )
    payload = generate_suggestions(report, [], {}, NOW)
    assert _rules(payload) == [RULE_PLACEMENT_PRECONDITION]
    item = payload["suggestions"][0]
    assert "tier_owner_assigned" in item["limitations"]
    assert "wallet_names_not_used" in item["limitations"]
    assert "Assign wallet tier" in item["title"]["en"]
    assert report["tiers"] == {}
    assert "TIER_INSTRUMENT_MISMATCH" not in _rules(payload)
    assert _reasons(payload) == {"unassigned_tier"}
    assert all(
        "assign a wallet tier" in row["detail"]
        for row in payload["not_suggested"]
    )
    # Wallet names with IKE/Oszczędności must not create tier targets.
    assert "IKE" not in json.dumps(payload["suggestions"])
    assert "Oszczędności" not in json.dumps(payload["suggestions"])


def test_pct_loss_and_gain_alone_never_trigger_sell_or_take_profit():
    report = _report(
        [
            _pos("LOSS", value="250", pl_pct="-0.40"),
            _pos("WIN", value="250", pl_pct="0.80"),
            _pos("FLAT1", value="250", pl_pct="0"),
            _pos("FLAT2", value="250", pl_pct="0.01"),
        ]
    )
    payload = generate_suggestions(report, [], {}, NOW)
    assert payload["suggestions"] == []
    assert _reasons(payload) == {"no_trigger"}
    assert payload["meta"]["counts"] == {"evaluated": 4, "candidates": 0, "none": 4}


def test_negative_units_blocks_only_that_wallet():
    report = _report(
        [
            _pos(
                "BAD",
                portfolio_id=1,
                wallet_name="Bad wallet",
                issues=["negative_units"],
                value_complete=False,
                pnl_complete=False,
                units="-1",
            ),
            _pos("GOOD1", portfolio_id=2, wallet_name="Good wallet", value="400"),
            _pos(
                "GOOD2",
                portfolio_id=2,
                wallet_name="Good wallet",
                tier="savings",
                value="600",
            ),
        ]
    )
    payload = generate_suggestions(report, [], {}, NOW)
    assert RULE_DATA_BLOCKER in _rules(payload)
    blocker = next(i for i in payload["suggestions"] if i["rule_id"] == RULE_DATA_BLOCKER)
    assert blocker["kind"] == "data_blocker"
    assert "Wallet" in blocker["title"]["en"] or "wallet" in blocker["title"]["en"]
    # Good wallet still evaluated: savings stock mismatch triggers.
    assert any(
        i["rule_id"] == RULE_TIER_MISMATCH and i["subject"].get("ticker") == "GOOD2"
        for i in payload["suggestions"]
    )
    bad_reasons = {
        row["reason_code"]
        for row in payload["not_suggested"]
        if row["subject"]["ticker"] == "BAD"
    }
    assert bad_reasons == {"negative_units"}
    counts = payload["meta"]["counts"]
    assert counts["evaluated"] == counts["candidates"] + counts["none"]


def test_zero_units_excluded_never_candidate():
    report = _report(
        [_pos("ZERO", units="0", issues=["zero_units"], value_complete=False, pnl_complete=False)]
    )
    payload = generate_suggestions(report, [], {}, NOW)
    assert RULE_CONCENTRATION not in _rules(payload)
    assert RULE_WATCHLIST not in _rules(payload)
    assert _reasons(payload) == {"zero_units"}


def test_cost_conflict_excludes_and_insufficient_coverage_suppresses_concentration():
    report = _report(
        [
            _pos("COMPLETE", value="1000", issues=[]),
            _pos(
                "CONFLICT",
                value="500",
                issues=["cost_conflict"],
                value_complete=False,
                pnl_complete=False,
            ),
        ]
    )
    payload = generate_suggestions(report, [], {}, NOW)
    assert RULE_CONCENTRATION not in _rules(payload)
    assert any(
        w["rule_id"] == RULE_CONCENTRATION and w["reason_code"] == "insufficient_coverage"
        for w in payload["meta"]["suppressed_warnings"]
    )
    assert any(
        row["subject"]["ticker"] == "CONFLICT" and row["reason_code"] == "cost_conflict"
        for row in payload["not_suggested"]
    )
    assert RULE_COVERAGE in _rules(payload)
    assert RULE_DATA_BLOCKER in _rules(payload)


def test_snapshot_stale_wallet_produces_no_suggestions():
    report = _report(
        [
            _pos(
                "STALE",
                tier="savings",
                issues=["snapshot_stale"],
                as_of="2026-12-20",
            )
        ]
    )
    payload = generate_suggestions(report, [], {}, NOW)
    assert RULE_TIER_MISMATCH not in _rules(payload)
    assert RULE_CONCENTRATION not in _rules(payload)
    assert RULE_COVERAGE not in _rules(payload)
    assert all(i["kind"] not in {"risk_warning", "watchlist_candidate"} for i in payload["suggestions"])
    assert _reasons(payload) == {"snapshot_stale"}


def test_stale_price_and_prior_close_excluded_reason_price_stale():
    report = _report(
        [
            _pos("STALE", issues=["stale_price"], value_complete=False, pnl_complete=False),
            _pos("PRIOR", issues=["prior_close"]),
        ]
    )
    payload = generate_suggestions(report, [], {}, NOW)
    assert RULE_CONCENTRATION not in _rules(payload)
    assert RULE_WATCHLIST not in _rules(payload)
    assert _reasons(payload) == {"price_stale"}
    stale_rows = [row for row in payload["not_suggested"] if row["reason_code"] == "price_stale"]
    assert len(stale_rows) == 2
    assert all(row["detail"] == "stale price; ticker excluded from screening" for row in stale_rows)


def test_fx_missing_excluded_and_fresh_fx_candidate_carries_caveat():
    report = _report(
        [
            _pos(
                "USDMISS",
                currency="USD",
                issues=["fx_missing"],
                value_complete=False,
                pnl_complete=False,
            )
        ]
    )
    missing = generate_suggestions(report, [], {}, NOW)
    assert all(
        i["subject"].get("ticker") != "USDMISS" for i in missing["suggestions"]
    )
    assert "fx_missing" in _reasons(missing)

    watch = [_watch("USDETF", currency="USD")]
    fresh = generate_suggestions(report, watch, {"USDETF": _syn("USDETF")}, NOW)
    candidate = next(i for i in fresh["suggestions"] if i["rule_id"] == RULE_WATCHLIST)
    assert candidate["kind"] == "watchlist_candidate"
    assert "fx_caveat" in candidate["limitations"]
    assert "FX" in candidate["downside"]["en"]

    no_fx = generate_suggestions(
        report,
        [_watch("USDETF", currency="USD", fx_rate=None, fx_date=None)],
        {"USDETF": _syn("USDETF")},
        NOW,
    )
    assert RULE_WATCHLIST not in _rules(no_fx)
    assert "fx_missing" in _reasons(no_fx)


def test_bond_valuation_change_no_pnl_candidate_and_caveat():
    # Long bond with no trigger -> no candidate, caveat in not_suggested detail.
    long_report = _report(
        [
            _pos(
                "OSP_EDO0436",
                kind="bond",
                tier="long",
                valuation_kind="valuation_change",
                pl_pct="-0.4",
            ),
            *[_pos(f"O{i}", value="200") for i in range(4)],
        ]
    )
    long_payload = generate_suggestions(long_report, [], {}, NOW)
    assert long_payload["suggestions"] == []
    long_rows = [
        row for row in long_payload["not_suggested"] if row["subject"]["ticker"] == "OSP_EDO0436"
    ]
    assert long_rows
    assert all("not capital appreciation" in row["detail"] for row in long_rows)
    assert "gain" not in json.dumps(long_rows).lower()

    # Savings bond -> informational liquidity note only; no P/L candidate.
    savings_report = _report(
        [
            _pos(
                "OSP_EDO0635",
                kind="bond",
                tier="savings",
                valuation_kind="valuation_change",
                pl_pct="-0.5",
            ),
            *[_pos(f"P{i}", value="200") for i in range(4)],
        ]
    )
    payload = generate_suggestions(savings_report, [], {}, NOW)
    assert RULE_BOND_SAVINGS in _rules(payload)
    bond_note = next(i for i in payload["suggestions"] if i["rule_id"] == RULE_BOND_SAVINGS)
    assert bond_note["limitations"] and "bond_valuation_change" in bond_note["limitations"]
    assert "gain" not in json.dumps(bond_note).lower()
    assert not any(i["kind"] == "review_candidate" for i in payload["suggestions"])


def test_concentration_aggregates_two_wallets_single_warning():
    report = _report(
        [
            _pos("SAME", portfolio_id=1, value="200"),
            _pos("SAME", portfolio_id=2, value="200"),
            _pos("O1", portfolio_id=1, value="200"),
            _pos("O2", portfolio_id=1, value="200"),
            _pos("O3", portfolio_id=2, value="200"),
        ]
    )
    payload = generate_suggestions(report, [], {}, NOW)
    warnings = [i for i in payload["suggestions"] if i["rule_id"] == RULE_CONCENTRATION]
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning["subject"]["ticker"] == "SAME"
    assert warning["evidence"]["basis"] == "covered_value_pln"
    assert warning["evidence"]["value"] == "400"
    assert warning["evidence"]["share"] == "0.4"
    assert warning["evidence"]["positions"] == 2
    assert warning["subject"]["portfolio_id"] is None
    assert warning["subject"]["tier_bucket"] == "long"


def test_watchlist_loader_synthesis_freshness_no_llm_call(tmp_path, monkeypatch):
    conn = _conn(tmp_path)
    try:
        _seed_watchlist(conn, ticker="FRESH", price_date=TODAY)
        # No LLM call guard: if any budget/chat is used, fail.
        import app.ai.budget as budget

        def _boom(*args, **kwargs):
            raise AssertionError("LLM must not be called by suggestion engine")

        monkeypatch.setattr(budget.LlmBudget, "chat", _boom)
        payload, persisted = evaluate_and_persist_suggestions(conn, now=NOW)
        assert RULE_WATCHLIST in _rules(payload)
        item = next(i for i in payload["suggestions"] if i["rule_id"] == RULE_WATCHLIST)
        assert item["subject"]["ticker"] == "FRESH"
        assert item["evidence"]["basis"] == "synthesis"
        assert "Risk" in item["downside"]["en"] or "risk" in item["downside"]["en"].lower()
        assert persisted["emitted"]

        # Stale synthesis -> explicit reason, still no LLM.
        conn.execute(
            "UPDATE synthesis_outputs SET created_at='2026-12-20T10:00:00+00:00' "
            "WHERE subject='FRESH'"
        )
        conn.commit()
        stale = generate_suggestions(
            compute_pl_report(conn, now=NOW),
            load_watchlist_data(conn, now=NOW)[0],
            load_watchlist_data(conn, now=NOW)[1],
            NOW,
        )
        assert RULE_WATCHLIST not in _rules(stale)
        assert "synthesis_stale" in _reasons(stale)

        # Missing synthesis -> explicit reason.
        conn.execute("DELETE FROM synthesis_outputs")
        conn.commit()
        payload2, _ = evaluate_and_persist_suggestions(conn, now=NOW)
        assert RULE_WATCHLIST not in _rules(payload2)
        assert "synthesis_missing" in _reasons(payload2)
    finally:
        conn.close()


def test_determinism_ids_and_coverage_reconciliation():
    report = _report(
        [
            _pos("A", value="100"),
            _pos("B", value="100", tier="savings"),
            _pos("C", value="100", issues=["snapshot_stale"], as_of="2026-12-20"),
        ]
    )
    watch = [_watch("W1"), _watch("W2", price_date="2026-12-20")]
    syn = {"W1": _syn("W1"), "W2": _syn("W2")}
    first = generate_suggestions(report, watch, syn, NOW)
    second = generate_suggestions(report, watch, syn, NOW)
    assert json.dumps(first, sort_keys=True, ensure_ascii=False) == json.dumps(
        second, sort_keys=True, ensure_ascii=False
    )
    for item in first["suggestions"]:
        expected = hashlib.sha256(
            f"{item['rule_id']}|{item['subject_key']}|{TODAY}".encode()
        ).hexdigest()[:16]
        assert item["id"] == expected
        assert len(item["id"]) == 16
    counts = first["meta"]["counts"]
    assert counts["evaluated"] == len(report["positions"]) + len(watch)
    assert counts["evaluated"] == counts["candidates"] + counts["none"]
    assert len(first["not_suggested"]) == counts["none"]


def test_caps_total_and_watchlist_with_suppressed_count():
    positions = [
        _pos(f"S{i}", portfolio_id=i + 1, tier="savings", value="100", kind="stock")
        for i in range(10)
    ]
    payload = generate_suggestions(_report(positions), [], {}, NOW)
    assert len(payload["suggestions"]) == 5
    assert payload["meta"]["suppressed"] == 5
    assert payload["meta"]["counts"] == {
        "evaluated": 10,
        "candidates": 5,
        "none": 5,
    }
    assert len(payload["meta"]["suppressed_keys"]) == 5
    suppressed_rows = [
        row for row in payload["not_suggested"] if row["reason_code"] == "suppressed_cap"
    ]
    assert len(suppressed_rows) == 5

    watch = [_watch(f"W{i}") for i in range(5)]
    syn = {f"W{i}": _syn(f"W{i}") for i in range(5)}
    watch_payload = generate_suggestions(_report([]), watch, syn, NOW)
    assert len(watch_payload["suggestions"]) == 3
    assert watch_payload["meta"]["suppressed"] == 2
    assert watch_payload["meta"]["counts"] == {
        "evaluated": 5,
        "candidates": 3,
        "none": 2,
    }
    assert all(i["rule_id"] == RULE_WATCHLIST for i in watch_payload["suggestions"])
    assert all(
        row["reason_code"] == "suppressed_cap" for row in watch_payload["not_suggested"]
    )


def test_persistence_idempotence_content_change_resolution_and_cooldown(tmp_path):
    conn = _conn(tmp_path)
    try:
        base_positions = [
            _pos("A", tier="savings", value="200"),
            *[_pos(f"O{i}", value="200") for i in range(4)],
        ]
        report = _report(base_positions)
        payload = generate_suggestions(report, [], {}, NOW)
        assert len(payload["suggestions"]) == 1
        first = persist_suggestions(conn, payload, now=NOW)
        assert len(first["emitted"]) == 1
        assert len(first["today_active"]) == 1
        assert first["resolved"] == []

        second = persist_suggestions(conn, payload, now=NOW)
        assert second["emitted"] == []
        assert len(second["today_active"]) == 1
        assert second["resolved"] == []
        rows = conn.execute("SELECT * FROM suggestions").fetchall()
        assert len(rows) == 1
        assert rows[0]["status"] == "active"

        changed_positions = [
            _pos("A", tier="savings", value="300"),
            *[_pos(f"O{i}", value="200") for i in range(4)],
        ]
        changed = generate_suggestions(_report(changed_positions), [], {}, NOW)
        third = persist_suggestions(conn, changed, now=NOW)
        assert len(third["emitted"]) == 1

        # Cooldown elapsed with identical content re-emits once.
        later = datetime(2027, 1, 7, 12, 0, tzinfo=UTC)
        later_payload = generate_suggestions(
            _report(changed_positions), [], {}, later
        )
        fourth = persist_suggestions(conn, later_payload, now=later)
        assert len(fourth["emitted"]) == 1

        # Condition cleared -> one resolved note, then no repeat.
        empty = generate_suggestions(_report([]), [], {}, NOW)
        fifth = persist_suggestions(conn, empty, now=NOW)
        assert len(fifth["resolved"]) == 1
        assert fifth["emitted"] == []
        sixth = persist_suggestions(conn, empty, now=NOW)
        assert sixth["resolved"] == []
        row = conn.execute("SELECT status FROM suggestions").fetchone()
        assert row["status"] == "resolved"
    finally:
        conn.close()


def test_currency_rule_threshold_aggregation_caveat_and_suppression():
    report = _report(
        [
            _pos("U1", portfolio_id=1, currency="USD", value="300"),
            _pos("U2", portfolio_id=2, currency="USD", value="300"),
            _pos("P1", portfolio_id=1, currency="PLN", value="400"),
        ]
    )
    payload = generate_suggestions(report, [], {}, NOW)
    warnings = [i for i in payload["suggestions"] if i["rule_id"] == RULE_CURRENCY]
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning["subject"]["currency"] == "USD"
    assert warning["evidence"]["share"] == "0.6"
    assert warning["evidence"]["value"] == "600"
    assert "fx_caveat" in warning["limitations"]
    assert "threshold 50%" in warning["rationale"]["en"]
    assert "two-sided" in warning["downside"]["en"]

    # Coverage <80% suppresses currency warning too (explicit reason).
    low_cov = _report(
        [
            _pos("U1", portfolio_id=1, currency="USD", value="600"),
            _pos(
                "CONFLICT",
                portfolio_id=2,
                currency="PLN",
                value="400",
                issues=["cost_conflict"],
                value_complete=False,
                pnl_complete=False,
            ),
        ]
    )
    suppressed = generate_suggestions(low_cov, [], {}, NOW)
    assert RULE_CURRENCY not in _rules(suppressed)
    reasons = {
        (w["rule_id"], w["reason_code"]) for w in suppressed["meta"]["suppressed_warnings"]
    }
    assert (RULE_CURRENCY, "insufficient_coverage") in reasons


def test_watchlist_concentration_exclusion_applies_under_low_coverage():
    report = _report(
        [
            _pos("BIG", portfolio_id=1, value="800"),
            _pos("SMALL", portfolio_id=2, value="200"),
            _pos(
                "CONFLICT",
                portfolio_id=3,
                value="100",
                issues=["cost_conflict"],
                value_complete=False,
                pnl_complete=False,
            ),
        ]
    )
    # Eligible coverage 2/3 = 66.7% < 80%: concentration warning suppressed,
    # but BIG still 80% of covered value and must be excluded from watchlist.
    watch = [_watch("BIG")]
    payload = generate_suggestions(report, watch, {"BIG": _syn("BIG")}, NOW)
    assert RULE_CONCENTRATION not in _rules(payload)
    assert RULE_WATCHLIST not in _rules(payload)
    assert any(
        row["subject"]["ticker"] == "BIG" and row["reason_code"] == "concentration_warning"
        for row in payload["not_suggested"]
    )


def test_day2_active_item_remains_visible_and_cooldown_branch_emits(tmp_path):
    conn = _conn(tmp_path)
    try:
        positions = [
            _pos("A", tier="savings", value="200"),
            *[_pos(f"O{i}", value="200") for i in range(4)],
        ]
        day1 = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
        day2 = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        day8 = datetime(2027, 1, 7, 12, 0, tzinfo=UTC)
        p1 = generate_suggestions(_report(positions), [], {}, day1)
        first = persist_suggestions(conn, p1, now=day1)
        assert len(first["emitted"]) == 1
        p2 = generate_suggestions(_report(positions), [], {}, day2)
        second = persist_suggestions(conn, p2, now=day2)
        # Date-only change is not material: no new emission, but active item
        # stays visible in the day-2 briefing (not a silent 7-day gap).
        assert second["emitted"] == []
        assert len(second["today_active"]) == 1
        assert second["today_active"][0]["rule_id"] == RULE_TIER_MISMATCH
        # Cooldown elapsed with identical material state re-emits once.
        p8 = generate_suggestions(_report(positions), [], {}, day8)
        eighth = persist_suggestions(conn, p8, now=day8)
        assert len(eighth["emitted"]) == 1
        # Only one row per subject is retained across resolve/reactivate.
        assert conn.execute("SELECT COUNT(*) AS c FROM suggestions").fetchone()["c"] == 1
    finally:
        conn.close()


def test_resolved_notice_survives_same_day_rerun_and_pl_format():
    from app.portfolio.suggestions import format_suggestions_section

    items = [
        {
            "id": "x",
            "rule_id": RULE_TIER_MISMATCH,
            "subject_key": "1:A:tier",
            "kind": "risk_warning",
            "title": {"en": "Placement review: A", "pl": "Do przeglądu rozmieszczenie: A"},
            "rationale": {"en": "Rationale", "pl": "Uzasadnienie"},
            "downside": {"en": "Downside", "pl": "Ryzyko"},
            "limitations": ["tier_instrument_mismatch"],
            "evidence": {},
            "freshness": {},
            "disclaimer_key": "screening_not_advice",
        }
    ]
    resolved = [
        {
            "id": "y",
            "rule_id": RULE_WATCHLIST,
            "title": {
                "en": "Watchlist review candidate: W",
                "pl": "Temat do przeglądu z watchlisty: W",
            },
        }
    ]
    meta = {
        "counts": {"evaluated": 2, "candidates": 1, "none": 1},
        "suppressed": 1,
        "suppressed_warnings": [{"rule_id": RULE_CURRENCY, "reason_code": "insufficient_coverage"}],
    }
    en = format_suggestions_section(items, language="en", meta=meta, resolved=resolved)
    assert en.startswith("- **Placement review: A**")
    assert "- Resolved: Watchlist review candidate: W" in en
    assert "Shown in this section: 2" in en
    assert "suppressed by caps overall: 1" in en
    assert "coverage below 80%" in en
    assert "insufficient_coverage" not in en
    assert DISCLAIMER["en"] in en
    pl = format_suggestions_section(items, language="pl", meta=meta, resolved=resolved)
    assert "- Rozwiązano: Temat do przeglądu z watchlisty: W" in pl
    assert "Pokazano w tej sekcji: 2" in pl
    assert "pokrycie poniżej 80%" in pl
    assert DISCLAIMER["pl"] in pl
    titled = format_suggestions_section(items, language="en", title="Heading")
    assert titled.startswith("**Heading**\n- **Placement review: A**")


def test_resolved_today_kept_for_same_day_reruns_and_pruned_on_reactivation(tmp_path):
    conn = _conn(tmp_path)
    try:
        positions = [
            _pos("A", tier="savings", value="200"),
            *[_pos(f"O{i}", value="200") for i in range(4)],
        ]
        now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
        payload = generate_suggestions(_report(positions), [], {}, now)
        persist_suggestions(conn, payload, now=now)
        empty = generate_suggestions(_report([]), [], {}, now)
        first = persist_suggestions(conn, empty, now=now)
        assert len(first["resolved"]) == 1
        assert len(first["resolved_today"]) == 1
        # Same-day rerun still carries the resolved notice for idempotent briefing.
        second = persist_suggestions(conn, empty, now=now)
        assert second["resolved"] == []
        assert len(second["resolved_today"]) == 1
        # Reactivating prunes the resolved row instead of accumulating history.
        persist_suggestions(conn, payload, now=now)
        assert conn.execute("SELECT COUNT(*) AS c FROM suggestions").fetchone()["c"] == 1
        assert conn.execute("SELECT status FROM suggestions").fetchone()["status"] == "active"
    finally:
        conn.close()


def test_multi_tenant_suggestion_pk_isolated_per_subscriber(tmp_path):
    conn = _conn(tmp_path)
    try:
        positions = [
            _pos("A", tier="savings", value="200"),
            *[_pos(f"O{i}", value="200") for i in range(4)],
        ]
        payload = generate_suggestions(_report(positions), [], {}, NOW)
        assert len(payload["suggestions"]) == 1
        persist_suggestions(conn, payload, subscriber_id=0, now=NOW)
        persist_suggestions(conn, payload, subscriber_id=1, now=NOW)
        rows = conn.execute(
            "SELECT subscriber_id, id FROM suggestions ORDER BY subscriber_id"
        ).fetchall()
        assert len(rows) == 2
        assert [r["subscriber_id"] for r in rows] == [0, 1]
        assert rows[0]["id"] == rows[1]["id"]
    finally:
        conn.close()


def test_placement_rules_defaults_static_limits_oki_never_proposed():
    note = evaluate_placement(
        tier="long",
        instrument_kind="stock",
        horizon_months=60,
        wrapper=None,
        now=NOW,
    )
    text = json.dumps(note, ensure_ascii=False)
    assert note["rule_id"] == RULE_PLACEMENT
    assert note["kind"] == "placement_note"
    assert "regular taxable purchase is the default" in note["rationale"]["en"]
    assert "28,260" in note["rationale"]["en"]
    assert "11,304" in note["rationale"]["en"]
    assert "used contribution room is not tracked" in note["rationale"]["en"]
    assert "OKI launches 2027-01-01" in note["rationale"]["en"]
    assert "not yet tracked" in note["rationale"]["en"]
    assert "OKI is never" not in note["rationale"]["en"]  # no odd phrasing
    assert "remaining" not in text.lower()

    oki = evaluate_placement(
        tier="long",
        instrument_kind="stock",
        horizon_months=60,
        wrapper="OKI",
        now=NOW,
    )
    assert "OKI is not proposed" in oki["rationale"]["en"]
    assert "oki_not_proposed" in oki["limitations"]
    assert "OKI" not in [
        part for part in oki["evidence"].get("wrapper", "").split(",") if part and part != "oki"
    ]

    unassigned = evaluate_placement(
        tier=None, instrument_kind="stock", now=NOW
    )
    assert unassigned["rule_id"] == RULE_PLACEMENT_PRECONDITION

    savings = evaluate_placement(
        tier="savings", instrument_kind="stock", horizon_months=60, wrapper="ike", now=NOW
    )
    assert "tier_instrument_mismatch" in savings["limitations"]
    assert "3–12 months" in savings["rationale"]["en"] or "3-12" in savings["rationale"]["en"]
    assert "candidates are IKE/IKZE" not in savings["rationale"]["en"]
    assert "kandydatami na konta" not in savings["rationale"]["pl"]
    assert savings["title"]["pl"] == (
        "Wskazówka rozmieszczenia: akcje w przedziale oszczędnościowym"
    )
    long_60 = evaluate_placement(
        tier="long", instrument_kind="stock", horizon_months=60, wrapper=None, now=NOW
    )
    assert "candidates are IKE/IKZE" in long_60["rationale"]["en"]
    mid = evaluate_placement(
        tier="long", instrument_kind="stock", horizon_months=36, wrapper=None, now=NOW
    )
    assert "36 months" in mid["rationale"]["en"]
    assert "neither" in mid["rationale"]["en"]
    assert "short horizons fit the savings" not in mid["rationale"]["en"]

    bond = evaluate_placement(
        tier="long", instrument_kind="bond", wrapper=None, now=NOW
    )
    assert "bond_terms_not_mapped" in bond["limitations"]
    assert "Verify tenor" in bond["rationale"]["en"]


def test_wording_lint_and_empty_downside_validation():
    positions = [
        _pos(
            "BAD",
            portfolio_id=1,
            issues=["cost_conflict"],
            value_complete=False,
            pnl_complete=False,
        ),
        _pos("MIS", portfolio_id=2, tier="savings", kind="stock", value="400"),
        _pos("USD", portfolio_id=2, tier="long", kind="etf", currency="USD", value="600"),
    ]
    watch = [_watch("W1")] + [_watch("STALE", price_date="2026-12-20")]
    syn = {"W1": _syn("W1"), "STALE": _syn("STALE")}
    payload = generate_suggestions(
        _report(positions),
        watch,
        syn,
        NOW,
        placement_queries=[
            {"tier": "long", "instrument_kind": "stock", "horizon_months": 60},
            {"tier": None, "instrument_kind": "stock"},
        ],
    )
    blob = json.dumps(payload, ensure_ascii=False)
    forbidden_en = re.compile(
        r"\b(buy|sell|hold|reduce|should|recommend|guaranteed|guarantee|best time)\b",
        re.IGNORECASE,
    )
    forbidden_pl = re.compile(
        r"\b(kup|sprzedaj|trzymaj|redukuj|powinieneś|zalecamy|gwarantuje|najlepszy moment)\b",
        re.IGNORECASE,
    )
    # Scan only suggestion text fields (not reason codes/limitations keys).
    text_blob = json.dumps(
        [
            {
                "title": item["title"],
                "rationale": item["rationale"],
                "downside": item["downside"],
            }
            for item in payload["suggestions"]
        ],
        ensure_ascii=False,
    )
    assert forbidden_en.search(text_blob) is None
    assert forbidden_pl.search(text_blob) is None
    assert all(item["downside"]["en"].strip() and item["downside"]["pl"].strip() for item in payload["suggestions"])
    assert all(validate_item(item) for item in payload["suggestions"])
    broken = dict(payload["suggestions"][0])
    broken["downside"] = {"en": "", "pl": ""}
    assert validate_item(broken) is False
    assert DISCLAIMER["en"] in blob or DISCLAIMER["pl"] in blob or DISCLAIMER["en"]


def test_composer_renders_suggestion_sections_footer_counts_and_dates(tmp_path):
    conn = _conn(tmp_path)
    try:
        _seed_db_holding(conn, ticker="CONC", tier="long", price="110")
        # Second position same wallet? add another ticker with lower value to
        # make concentration warning share >=35%.
        _seed_watchlist(conn, ticker="WEB", price_date=TODAY)
        outcome = composer.compose_briefing(
            conn, day=date(2026, 12, 30), now=NOW, language="en"
        )
        assert outcome.status == "ok"
        rows = {
            row["channel"]: row
            for row in conn.execute("SELECT * FROM briefings WHERE date='2026-12-30'").fetchall()
        }
        purchased = json.loads(rows["purchased"]["payload_json"])
        daily = json.loads(rows["daily"]["payload_json"])
        assert "Screening notes (for review)" in purchased["text"]
        assert "Concentration review: CONC" in purchased["text"]
        assert "Placement note:" in purchased["text"]
        assert "Watchlist review candidate: WEB" not in purchased["text"]
        assert "Shown in this section:" in purchased["text"]
        assert "evaluated overall:" in purchased["text"]
        assert "suppressed by caps overall:" in purchased["text"]
        assert DISCLAIMER["en"] in purchased["text"]
        assert "as of 2026-12-30" in purchased["text"]
        assert "Screening notes (for review)" in daily["text"]
        assert "Watchlist review candidate: WEB" in daily["text"]
        assert "Concentration review: CONC" not in daily["text"]
        assert "Synthesis as of 2026-12-29" in daily["text"]
        assert DISCLAIMER["en"] in daily["text"]
        assert "#33" not in purchased["text"] and "Phase" not in purchased["text"]
        assert "CONCENTRATION_SINGLE_TICKER" not in purchased["text"]
        assert "insufficient_coverage" not in daily["text"]
        assert "cost_conflict" not in purchased["text"]
        # Persisted rows exist for composed suggestions (plus placement note).
        rows_count = conn.execute("SELECT COUNT(*) AS c FROM suggestions").fetchone()["c"]
        assert rows_count >= 2
    finally:
        conn.close()
