"""Migration runner guards (roadmap 1.6 / ADR 0005): clean apply, idempotent,
checksum gate."""

from __future__ import annotations

import pytest

from app.db.connection import connect
from app.db.migrate import apply_migrations

EXPECTED_TABLES = {
    "sources", "articles", "symbols", "portfolios", "holdings", "prices",
    "fx_rates", "briefings", "llm_calls", "job_runs", "secrets", "settings",
}


def test_fresh_apply_clean_then_idempotent(tmp_path):
    conn = connect(tmp_path / "m.db")
    try:
        assert apply_migrations(conn) == [1]  # fresh: applies 0001
        assert apply_migrations(conn) == []  # upgrade path: nothing new
        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert EXPECTED_TABLES <= tables
    finally:
        conn.close()


def test_checksum_mismatch_is_fatal(tmp_path):
    mig_dir = tmp_path / "migrations"
    mig_dir.mkdir()
    sql = "CREATE TABLE probe (id INTEGER PRIMARY KEY);"
    (mig_dir / "0001_probe.sql").write_text(sql, encoding="utf-8")
    conn = connect(tmp_path / "m.db")
    try:
        apply_migrations(conn, mig_dir)
        # editing an applied migration must abort the next boot
        (mig_dir / "0001_probe.sql").write_text(sql + "\n-- tampered", encoding="utf-8")
        with pytest.raises(RuntimeError, match="checksum mismatch"):
            apply_migrations(conn, mig_dir)
    finally:
        conn.close()
