"""Versioned seed catalog for the symbol registry (Phase 2.0).

The GPW archive seed is generated from verified `archiwum-notowan` output
(2026-12-29 snapshot) for stocks, indices, ETFs and bonds: canonical symbols
(`GPW` exchange) plus exact `gpw_xls` mappings. The seed loader is
idempotent and never overrides owner edits (`asset_class`, `active`).
US large caps / other venues are added separately — never invented here.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from app.symbols.registry import upsert_mapping, upsert_symbol

_SEED_PATH = Path(__file__).with_name("gpw_archive_seed.json")
_seed_data = json.loads(_SEED_PATH.read_text(encoding="utf-8"))

SEED_SYMBOLS: tuple[dict[str, Any], ...] = tuple(_seed_data["symbols"])
SEED_MAPPINGS: tuple[dict[str, Any], ...] = tuple(_seed_data["mappings"])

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
            ticker = spec["ticker"].strip().upper()
            exchange = spec["exchange"].strip().upper()
            existing = conn.execute(
                "SELECT id FROM symbols WHERE ticker = ? AND exchange = ?",
                (ticker, exchange),
            ).fetchone()
            if existing is not None:
                # Insert-only seed: never overwrite owner-edited fields on an
                # existing symbol (name/currency/isin/asset_class/active).
                continue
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
