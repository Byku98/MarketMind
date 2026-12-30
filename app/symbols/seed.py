"""Versioned seed catalog for the symbol registry (Phase 2.0).

Initial seed is intentionally minimal: index containers known from the
design. Equity/ETF symbols and their per-source mappings are populated from
verified GPW archive output in #11 — never invented here.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from app.symbols.registry import upsert_mapping, upsert_symbol

SEED_SYMBOLS: tuple[dict[str, Any], ...] = (
    {
        "ticker": "WIG20",
        "exchange": "GPW",
        "name": "WIG20",
        "asset_class": "index",
        "currency": "PLN",
    },
    {
        "ticker": "WIG80",
        "exchange": "GPW",
        "name": "WIG80",
        "asset_class": "index",
        "currency": "PLN",
    },
)

SEED_MAPPINGS: tuple[dict[str, Any], ...] = ()

SEED_CATALOG: dict[str, tuple[dict[str, Any], ...]] = {
    "symbols": SEED_SYMBOLS,
    "mappings": SEED_MAPPINGS,
}


def seed_catalog(
    conn: sqlite3.Connection,
    catalog: dict[str, tuple[dict[str, Any], ...]] | None = None,
) -> dict[str, int]:
    """Idempotently apply a catalog seed (defaults to the repo seed).

    Atomic inside a SAVEPOINT; the caller owns the outer transaction/commit.
    """
    data = SEED_CATALOG if catalog is None else catalog
    symbols = data.get("symbols", ())
    mappings = data.get("mappings", ())

    conn.execute("SAVEPOINT seed_catalog")
    try:
        for spec in symbols:
            upsert_symbol(
                conn,
                spec["ticker"],
                spec["exchange"],
                name=spec.get("name"),
                asset_class=spec.get("asset_class"),
                currency=spec.get("currency"),
                isin=spec.get("isin"),
            )

        for mapping in mappings:
            row = conn.execute(
                "SELECT id FROM symbols WHERE ticker = ? AND exchange = ?",
                (mapping["ticker"].strip().upper(), mapping["exchange"].strip().upper()),
            ).fetchone()
            if row is None:
                raise ValueError(
                    "mapping references unknown symbol "
                    f"{mapping['ticker']}/{mapping['exchange']}"
                )
            upsert_mapping(
                conn,
                int(row["id"]),
                mapping["source"],
                mapping["source_symbol"],
                source_exchange=mapping.get("source_exchange", ""),
                notes=mapping.get("notes"),
            )
    except Exception:
        conn.execute("ROLLBACK TO seed_catalog")
        conn.execute("RELEASE seed_catalog")
        raise
    conn.execute("RELEASE seed_catalog")
    return {"symbols": len(symbols), "mappings": len(mappings)}
