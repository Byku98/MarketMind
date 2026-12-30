"""Symbol registry helpers (Phase 2.0, #10/#79; docs/tech/symbol-registry.md).

Canonical identity: ``symbols(ticker, exchange)`` with short exchange
namespaces (``GPW`` / ``US``). Per-source spellings live in
``symbol_mappings`` and are looked up by exact match only — never guessed.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

ASSET_CLASSES = frozenset({"stock", "etf", "index", "bond", "other"})


def _utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def resolve_symbol(
    conn: sqlite3.Connection,
    source: str,
    source_symbol: str,
    source_exchange: str = "",
) -> int | None:
    """Return the canonical symbol id for an exact active source mapping.

    ``None`` means unmapped or inactive (caller skips and counts the row); no
    fuzzy or case-insensitive matching happens here.
    """
    row = conn.execute(
        """
        SELECT m.symbol_id
        FROM symbol_mappings AS m
        JOIN symbols AS s ON s.id = m.symbol_id
        WHERE m.source = ?
          AND m.source_exchange = ?
          AND m.source_symbol = ?
          AND m.active = 1
          AND s.active = 1
        """,
        (source, source_exchange, source_symbol),
    ).fetchone()
    return int(row["symbol_id"]) if row else None


def mapping_for(
    conn: sqlite3.Connection,
    symbol_id: int,
    source: str,
    source_exchange: str = "",
) -> str | None:
    """Return the active source symbol for a canonical symbol (e.g. Yahoo)."""
    row = conn.execute(
        """
        SELECT source_symbol
        FROM symbol_mappings
        WHERE symbol_id = ?
          AND source = ?
          AND source_exchange = ?
          AND active = 1
        LIMIT 1
        """,
        (symbol_id, source, source_exchange),
    ).fetchone()
    return str(row["source_symbol"]) if row else None


def upsert_symbol(
    conn: sqlite3.Connection,
    ticker: str,
    exchange: str,
    *,
    name: str | None = None,
    asset_class: str | None = None,
    currency: str | None = None,
    isin: str | None = None,
    active: int | None = None,
) -> int:
    """Insert or update a canonical symbol; idempotent by (ticker, exchange).

    Omitted (``None``) optional fields preserve an existing row's values —
    re-seeding never reactivates an owner-deactivated symbol or changes its
    asset class.
    """
    canonical_ticker = ticker.strip().upper()
    canonical_exchange = exchange.strip().upper()
    if not canonical_ticker or not canonical_exchange:
        raise ValueError("ticker and exchange are required")
    if asset_class is not None and asset_class not in ASSET_CLASSES:
        raise ValueError(f"unknown asset_class: {asset_class!r}")

    now = _utcnow()
    row = conn.execute(
        "SELECT id FROM symbols WHERE ticker = ? AND exchange = ?",
        (canonical_ticker, canonical_exchange),
    ).fetchone()
    if row is None:
        cur = conn.execute(
            """
            INSERT INTO symbols
                (ticker, exchange, name, active, asset_class, currency, isin, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                canonical_ticker,
                canonical_exchange,
                name,
                1 if active is None else active,
                asset_class or "stock",
                currency,
                isin,
                now,
            ),
        )
        return int(cur.lastrowid)

    symbol_id = int(row["id"])
    conn.execute(
        """
        UPDATE symbols
        SET name = COALESCE(?, name),
            asset_class = COALESCE(?, asset_class),
            currency = COALESCE(?, currency),
            isin = COALESCE(?, isin),
            active = COALESCE(?, active),
            updated_at = ?
        WHERE id = ?
        """,
        (name, asset_class, currency, isin, active, now, symbol_id),
    )
    return symbol_id


def upsert_mapping(
    conn: sqlite3.Connection,
    symbol_id: int,
    source: str,
    source_symbol: str,
    *,
    source_exchange: str = "",
    notes: str | None = None,
    active: int | None = None,
) -> int:
    """Insert or update a source mapping; idempotent by the source key.

    Omitted ``active`` preserves an existing row's value.
    """
    now = _utcnow()
    row = conn.execute(
        """
        SELECT id FROM symbol_mappings
        WHERE source = ? AND source_exchange = ? AND source_symbol = ?
        """,
        (source, source_exchange, source_symbol),
    ).fetchone()
    if row is None:
        cur = conn.execute(
            """
            INSERT INTO symbol_mappings
                (symbol_id, source, source_symbol, source_exchange, active, notes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                symbol_id,
                source,
                source_symbol,
                source_exchange,
                1 if active is None else active,
                notes,
                now,
            ),
        )
        return int(cur.lastrowid)

    mapping_id = int(row["id"])
    conn.execute(
        """
        UPDATE symbol_mappings
        SET symbol_id = ?,
            active = COALESCE(?, active),
            notes = COALESCE(?, notes),
            updated_at = ?
        WHERE id = ?
        """,
        (symbol_id, active, notes, now, mapping_id),
    )
    return mapping_id


def current_constituents(
    conn: sqlite3.Connection,
    container_id: int,
    as_of: str | None = None,
) -> list[int]:
    """Member symbol ids of an index/ETF container as of a YYYY-MM-DD date."""
    day = as_of or _today()
    rows = conn.execute(
        """
        SELECT member_id
        FROM symbol_constituents
        WHERE container_id = ?
          AND valid_from <= ?
          AND (valid_to IS NULL OR valid_to >= ?)
        ORDER BY member_id
        """,
        (container_id, day, day),
    ).fetchall()
    return [int(row["member_id"]) for row in rows]
