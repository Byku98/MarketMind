"""Migration runner guards (roadmap 1.6 / ADR 0005): clean apply, idempotent,
checksum gate."""

from __future__ import annotations

from importlib import resources

import pytest

from app.db.connection import connect
from app.db.migrate import apply_migrations

EXPECTED_TABLES = {
    "sources", "articles", "symbols", "portfolios", "holdings", "prices",
    "fx_rates", "briefings", "llm_calls", "job_runs", "secrets", "settings",
    "symbol_mappings", "symbol_constituents", "prefilter_verdicts",
    "synthesis_outputs", "content_summaries", "suggestions", "bond_notes",
    "subscribers", "subscriber_profiles", "subscriber_tracked_symbols",
    "subscriber_purchases", "subscriber_sources", "subscriber_channel_routes",
    "audit_log",
}


def test_fresh_apply_clean_then_idempotent(tmp_path):
    conn = connect(tmp_path / "m.db")
    try:
        assert apply_migrations(conn) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]  # fresh: 0001-0010
        assert apply_migrations(conn) == []  # upgrade path: nothing new
        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert EXPECTED_TABLES <= tables
    finally:
        conn.close()


def test_upgrade_from_0001_adds_registry_schema(tmp_path):
    mig_dir = tmp_path / "migrations"
    mig_dir.mkdir()
    package = resources.files("app.db.migrations")
    files = {
        m.name: m.read_text(encoding="utf-8")
        for m in package.iterdir()
        if m.name.endswith(".sql")
    }
    (mig_dir / "0001_init.sql").write_text(files["0001_init.sql"], encoding="utf-8")
    conn = connect(tmp_path / "up.db")
    try:
        assert apply_migrations(conn, mig_dir) == [1]
        conn.execute(
            "INSERT INTO symbols (ticker, exchange, name, active) VALUES ('PKO', 'GPW', 'PKO', 1)"
        )
        conn.commit()
        (mig_dir / "0002_symbol_registry.sql").write_text(
            files["0002_symbol_registry.sql"], encoding="utf-8"
        )
        assert apply_migrations(conn, mig_dir) == [2]
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(symbols)")}
        assert {"asset_class", "currency", "isin", "updated_at"} <= columns
        row = conn.execute(
            "SELECT asset_class, updated_at FROM symbols WHERE ticker = 'PKO'"
        ).fetchone()
        assert row["asset_class"] == "stock"
        assert row["updated_at"] == "2026-12-30T00:00:00+00:00"
        (mig_dir / "0003_articles_content.sql").write_text(
            files["0003_articles_content.sql"], encoding="utf-8"
        )
        assert apply_migrations(conn, mig_dir) == [3]
        article_cols = {r["name"] for r in conn.execute("PRAGMA table_info(articles)")}
        assert {"summary", "content", "content_status", "fetched_at", "content_attempts"} <= (
            article_cols
        )
        (mig_dir / "0004_prefilter_verdicts.sql").write_text(
            files["0004_prefilter_verdicts.sql"], encoding="utf-8"
        )
        assert apply_migrations(conn, mig_dir) == [4]
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert "prefilter_verdicts" in tables
        (mig_dir / "0005_synthesis_outputs.sql").write_text(
            files["0005_synthesis_outputs.sql"], encoding="utf-8"
        )
        assert apply_migrations(conn, mig_dir) == [5]
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert "synthesis_outputs" in tables
        (mig_dir / "0006_content_summaries.sql").write_text(
            files["0006_content_summaries.sql"], encoding="utf-8"
        )
        assert apply_migrations(conn, mig_dir) == [6]
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert "content_summaries" in tables
        (mig_dir / "0007_briefing_delivery.sql").write_text(
            files["0007_briefing_delivery.sql"], encoding="utf-8"
        )
        assert apply_migrations(conn, mig_dir) == [7]
        briefing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(briefings)")}
        assert {"delivery_attempts", "delivered_at", "delivery_error"} <= briefing_cols
        (mig_dir / "0008_suggestions.sql").write_text(
            files["0008_suggestions.sql"], encoding="utf-8"
        )
        assert apply_migrations(conn, mig_dir) == [8]
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert "suggestions" in tables
        suggestion_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(suggestions)")
        }
        assert {
            "id",
            "subscriber_id",
            "rule_id",
            "subject_key",
            "kind",
            "payload_json",
            "first_seen_at",
            "last_emitted_at",
            "status",
        } <= suggestion_cols
        (mig_dir / "0009_bond_notes.sql").write_text(
            files["0009_bond_notes.sql"], encoding="utf-8"
        )
        assert apply_migrations(conn, mig_dir) == [9]
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert "bond_notes" in tables
        bond_cols = {r["name"] for r in conn.execute("PRAGMA table_info(bond_notes)")}
        assert {"as_of", "content_hash", "payload_json", "created_at"} <= bond_cols
        (mig_dir / "0010_multitenant_discord.sql").write_text(
            files["0010_multitenant_discord.sql"], encoding="utf-8"
        )
        assert apply_migrations(conn, mig_dir) == [10]
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert {
            "subscribers",
            "subscriber_profiles",
            "subscriber_tracked_symbols",
            "subscriber_purchases",
            "subscriber_sources",
            "subscriber_channel_routes",
            "audit_log",
        } <= tables
        llm_cols = {r["name"] for r in conn.execute("PRAGMA table_info(llm_calls)")}
        assert "subscriber_id" in llm_cols
        job_cols = {r["name"] for r in conn.execute("PRAGMA table_info(job_runs)")}
        assert "subscriber_id" in job_cols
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
