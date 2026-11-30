"""Versioned SQL migration runner (ADR 0005)."""

from __future__ import annotations

import hashlib
import sqlite3
from importlib import resources
from pathlib import Path

_MIGRATIONS_PKG = "app.db.migrations"


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode()).hexdigest()


def _load_migrations(dir_path: Path | None) -> list[tuple[int, str, str]]:
    """Return [(version, sql, checksum)] sorted by version."""
    entries: list[tuple[int, str, str]] = []
    if dir_path is not None:
        files = sorted(dir_path.glob("*.sql"))
        sources = [(f.name, f.read_text(encoding="utf-8")) for f in files]
    else:  # packaged install: read from the package itself
        files = sorted(
            (m for m in resources.files(_MIGRATIONS_PKG).iterdir() if m.name.endswith(".sql")),
            key=lambda m: m.name,
        )
        sources = [(m.name, m.read_text(encoding="utf-8")) for m in files]
    for name, sql in sources:
        version = int(name.split("_", 1)[0])
        entries.append((version, sql, _checksum(sql)))
    versions = [v for v, _, _ in entries]
    if len(set(versions)) != len(versions):
        raise RuntimeError(f"Duplicate migration versions: {versions}")
    return entries


def apply_migrations(conn: sqlite3.Connection, migrations_dir: Path | None = None) -> list[int]:
    """Bring the DB up to head. Idempotent; checksum-gated; atomic per migration."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_version (
            version   INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL,
            checksum  TEXT NOT NULL
        )
        """
    )
    applied = {
        row["version"]: row["checksum"]
        for row in conn.execute("SELECT version, checksum FROM schema_version")
    }
    ran: list[int] = []
    for version, sql, checksum in _load_migrations(migrations_dir):
        if version in applied:
            if applied[version] != checksum:
                raise RuntimeError(
                    f"Migration {version:04d} checksum mismatch — "
                    "applied migrations must never be edited"
                )
            continue
        conn.execute("BEGIN")
        try:
            conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_version (version, applied_at, checksum) VALUES (?, ?, ?)",
                (version, _utcnow(), checksum),
            )
            conn.execute("COMMIT")
        except sqlite3.Error:
            conn.execute("ROLLBACK")
            raise
        ran.append(version)
    return ran


def _utcnow() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="seconds")
