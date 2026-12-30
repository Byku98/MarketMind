"""Symbol registry guards (Phase 2.0, #79): exact mapping lookup, unmapped
skip, source namespaces, dynamic composition history, idempotent seed."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.symbols.registry import (
    current_constituents,
    mapping_for,
    resolve_symbol,
    upsert_mapping,
    upsert_symbol,
)
from app.symbols.seed import seed_catalog


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "registry.db")
    apply_migrations(conn)
    return conn


def test_exact_mapping_lookup_never_guesses(tmp_path):
    conn = _conn(tmp_path)
    try:
        pko = upsert_symbol(
            conn,
            " pko ",
            "gpw",
            name="PKO Bank Polski",
            asset_class="stock",
            currency="PLN",
        )
        upsert_mapping(conn, pko, "gpw_xls", "PKO")
        upsert_mapping(conn, pko, "yahoo_rss", "PKO.WA")

        assert resolve_symbol(conn, "gpw_xls", "PKO") == pko
        assert mapping_for(conn, pko, "yahoo_rss") == "PKO.WA"
        # exact lookup: case and suffix mismatches are unmapped, not guessed
        assert resolve_symbol(conn, "gpw_xls", "pko") is None
        assert resolve_symbol(conn, "gpw_xls", "PKO.WA") is None
        assert resolve_symbol(conn, "yahoo_rss", "PKO") is None
        assert resolve_symbol(conn, "gpw_xls", "MISSING") is None
    finally:
        conn.close()


def test_source_exchange_namespace_is_part_of_mapping_key(tmp_path):
    conn = _conn(tmp_path)
    try:
        sym = upsert_symbol(conn, "ABC", "GPW", asset_class="stock")
        upsert_mapping(conn, sym, "vendor", "ABC", source_exchange="GPW")
        upsert_mapping(conn, sym, "vendor", "ABC.US", source_exchange="US")

        assert resolve_symbol(conn, "vendor", "ABC", source_exchange="GPW") == sym
        assert resolve_symbol(conn, "vendor", "ABC", source_exchange="US") is None
        assert resolve_symbol(conn, "vendor", "ABC") is None
        assert mapping_for(conn, sym, "vendor", source_exchange="US") == "ABC.US"
    finally:
        conn.close()


def test_two_active_mappings_for_same_symbol_source_rejected(tmp_path):
    conn = _conn(tmp_path)
    try:
        sym = upsert_symbol(conn, "AAPL", "US", asset_class="stock")
        upsert_mapping(conn, sym, "yahoo_rss", "AAPL")
        with pytest.raises(sqlite3.IntegrityError):
            upsert_mapping(conn, sym, "yahoo_rss", "AAPL.US")
    finally:
        conn.close()


def test_inactive_mapping_or_symbol_is_not_resolved(tmp_path):
    conn = _conn(tmp_path)
    try:
        pko = upsert_symbol(conn, "PKO", "GPW", asset_class="stock")
        upsert_mapping(conn, pko, "gpw_xls", "PKO", active=0)
        assert resolve_symbol(conn, "gpw_xls", "PKO") is None

        upsert_mapping(conn, pko, "gpw_xls", "PKO", active=1)
        conn.execute("UPDATE symbols SET active = 0 WHERE id = ?", (pko,))
        assert resolve_symbol(conn, "gpw_xls", "PKO") is None
    finally:
        conn.close()


def test_constituents_history_supports_as_of_queries(tmp_path):
    conn = _conn(tmp_path)
    try:
        index = upsert_symbol(conn, "WIG20", "GPW", asset_class="index")
        old = upsert_symbol(conn, "OLD", "GPW", asset_class="stock")
        new = upsert_symbol(conn, "NEW", "GPW", asset_class="stock")
        conn.execute(
            """
            INSERT INTO symbol_constituents
                (container_id, member_id, valid_from, valid_to, source)
            VALUES (?, ?, '2026-01-01', '2026-03-19', 'manual'),
                   (?, ?, '2026-03-20', NULL, 'manual')
            """,
            (index, old, index, new),
        )

        assert current_constituents(conn, index, as_of="2026-03-19") == [old]
        assert current_constituents(conn, index, as_of="2026-03-20") == [new]
        assert current_constituents(conn, index, as_of="2025-12-31") == []
    finally:
        conn.close()


def test_asset_class_check_constraint_rejects_unknown(tmp_path):
    conn = _conn(tmp_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO symbols (ticker, exchange, asset_class) VALUES ('X', 'GPW', 'bogus')"
            )
    finally:
        conn.close()


def test_seed_catalog_is_idempotent_and_preserves_owner_state(tmp_path):
    conn = _conn(tmp_path)
    try:
        catalog = {
            "symbols": (
                {
                    "ticker": "WIG20",
                    "exchange": "GPW",
                    "name": "WIG20",
                    "asset_class": "index",
                    "currency": "PLN",
                },
                {
                    "ticker": "PKO",
                    "exchange": "GPW",
                    "name": "PKO Bank Polski",
                    "asset_class": "stock",
                    "currency": "PLN",
                },
            ),
            "mappings": (
                {
                    "ticker": "PKO",
                    "exchange": "GPW",
                    "source": "gpw_xls",
                    "source_symbol": "PKO",
                },
                {
                    "ticker": "PKO",
                    "exchange": "GPW",
                    "source": "yahoo_rss",
                    "source_symbol": "PKO.WA",
                },
            ),
        }

        first = seed_catalog(conn, catalog)
        conn.commit()
        # owner deactivates + retypes a symbol; a re-seed must not override
        # owner-edited fields on an existing symbol
        conn.execute(
            "UPDATE symbols SET active = 0, asset_class = 'other', currency = 'USD' "
            "WHERE ticker = 'WIG20'"
        )
        second = seed_catalog(conn, catalog)
        conn.commit()

        assert first == second
        assert conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0] == len(
            catalog["symbols"]
        )
        assert conn.execute("SELECT COUNT(*) FROM symbol_mappings").fetchone()[0] == 2
        row = conn.execute(
            "SELECT active, asset_class, currency FROM symbols WHERE ticker = 'WIG20'"
        ).fetchone()
        assert (row["active"], row["asset_class"], row["currency"]) == (0, "other", "USD")
        pko = resolve_symbol(conn, "gpw_xls", "PKO")
        assert pko is not None
        assert mapping_for(conn, pko, "yahoo_rss") == "PKO.WA"
    finally:
        conn.close()


def test_seed_catalog_empty_catalog_does_not_fall_back_to_default(tmp_path):
    conn = _conn(tmp_path)
    try:
        assert seed_catalog(conn, {}) == {"symbols": 0, "mappings": 0}
        assert conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0] == 0
    finally:
        conn.close()


def test_seed_catalog_rolls_back_partial_writes_on_bad_mapping(tmp_path):
    conn = _conn(tmp_path)
    try:
        with pytest.raises(ValueError, match="unknown symbol"):
            seed_catalog(
                conn,
                {
                    "symbols": (
                        {"ticker": "NEWX", "exchange": "GPW", "asset_class": "stock"},
                    ),
                    "mappings": (
                        {
                            "ticker": "NOPE",
                            "exchange": "GPW",
                            "source": "gpw_xls",
                            "source_symbol": "NOPE",
                        },
                    ),
                },
            )
        assert conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0] == 0
    finally:
        conn.close()
