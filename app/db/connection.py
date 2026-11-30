"""SQLite connection management (ADR 0001)."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

_PRAGMAS = (
    "PRAGMA journal_mode=WAL",  # concurrent readers, crash-safe writes
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=5000",
)


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open a connection with the pragmas EVERY connection must carry.

    WAL is persistent per-database, but busy_timeout and foreign_keys are
    per-connection — so all three are (re)applied unconditionally here.
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    for pragma in _PRAGMAS:
        conn.execute(pragma)
    return conn


class Database:
    """Owns the DB path; hands out one pragma-correct connection per thread.

    FastAPI runs sync endpoints in a worker threadpool while lifespan/scheduler
    code runs elsewhere — SQLite connections are not thread-safe to share, so
    each thread gets its own (WAL makes concurrent readers cheap).
    """

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self._local = threading.local()

    def connection(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = connect(self.db_path)
            self._local.conn = conn
        return conn

    def ping(self) -> bool:
        try:
            self.connection().execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None
