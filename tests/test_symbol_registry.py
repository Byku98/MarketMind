"""Symbol registry guards (Phase 2.0, #79): exact mapping lookup, unmapped
skip, dynamic composition history, idempotent seed."""

from __future__ import annotations

from pathlib import Path

from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.symbols.registry import (
    current_constituents,
    mapping_for,
    resolve_symbol,
    upsert_mapping,
    upsert_symbol,
)
from app.symbols.seed import SEED_SYMBOLS, seed_catalog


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


def test_seed_catalog_is_idempotent(tmp_path):
    conn = _conn(tmp_path)
    try:
        catalog = {
            "symbols": (
                *SEED_SYMBOLS,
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
        second = seed_catalog(conn, catalog)

        assert first == second
        assert conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0] == len(
            catalog["symbols"]
        )
        assert conn.execute("SELECT COUNT(*) FROM symbol_mappings").fetchone()[0] == 2
        pko = resolve_symbol(conn, "gpw_xls", "PKO")
        assert pko is not None
        assert mapping_for(conn, pko, "yahoo_rss") == "PKO.WA"

        default_counts = seed_catalog(conn)
        assert default_counts["mappings"] == 0
        assert resolve_symbol(conn, "gpw_xls", "PKO") == pko
    finally:
        conn.close()
