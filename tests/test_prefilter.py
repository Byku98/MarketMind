"""Pre-filter rules engine guards (Phase 3.1, #28): rule decisions + audit
rows, config-driven overrides, kept-only triage gate, zero LLM calls."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.ai import prefilter
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger
from app.symbols.registry import upsert_symbol


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "prefilter.db")
    apply_migrations(conn)
    return conn


def _source(conn, name: str) -> int:
    cur = conn.execute(
        "INSERT INTO sources (kind, name, url, active) VALUES ('rss', ?, 'https://x.test/rss', 1)",
        (name,),
    )
    return int(cur.lastrowid)


def _article(
    conn,
    url_hash: str,
    source_id: int,
    title: str,
    *,
    collected_at: datetime,
    published_at: datetime | None = None,
    content: str = "",
    content_hash: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO articles
            (url_hash, source_id, title, url, published_at, collected_at,
             content_hash, summary, content)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            url_hash,
            source_id,
            title,
            f"https://x.test/{url_hash}",
            published_at.isoformat(timespec="seconds") if published_at else None,
            collected_at.isoformat(timespec="seconds"),
            content_hash,
            content,
            content,
        ),
    )


def _test_config(**overrides) -> prefilter.PrefilterConfig:
    base = dict(
        version="test-v1",
        max_age_hours=24,
        min_score=0.5,
        default_source_weight=0.05,
        source_weights={"good_source": 0.7, "low_source": 0.1},
        keyword_weights={"inflacj": 0.4, "stop": 0.2},
        negative_keywords={"krypto": 0.5},
        symbol_bonus=0.6,
        symbol_min_length=3,
        batch_limit=100,
        dedupe_window_hours=48,
    )
    base.update(overrides)
    return prefilter.PrefilterConfig(**base)


def test_prefilter_rules_verdicts_and_triage_gate(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        good = _source(conn, "good_source")
        low = _source(conn, "low_source")
        upsert_symbol(conn, "PKOBP", "GPW", asset_class="stock")

        _article(
            conn,
            "stale",
            good,
            "Stary raport o rynku",
            collected_at=now,
            published_at=now - timedelta(hours=48),
        )
        _article(
            conn,
            "symbol",
            good,
            "PKO BP zyskuje po wynikach",
            collected_at=now - timedelta(minutes=1),
            published_at=now - timedelta(minutes=30),
        )
        _article(
            conn,
            "duplicate",
            good,
            "PKO BP zyskuje po wynikach",
            collected_at=now - timedelta(minutes=2),
            published_at=now - timedelta(minutes=20),
        )
        _article(
            conn,
            "keyword",
            low,
            "Inflacja i stopy procentowe w Polsce",
            collected_at=now - timedelta(minutes=3),
            published_at=now - timedelta(minutes=25),
        )
        _article(
            conn,
            "low",
            low,
            "Poradnik ogrodniczy na wiosnę",
            collected_at=now - timedelta(minutes=4),
            published_at=now - timedelta(minutes=20),
        )
        _article(
            conn,
            "negative",
            low,
            "Krypto poradnik inwestycyjny",
            collected_at=now - timedelta(minutes=5),
            published_at=now - timedelta(minutes=20),
        )
        conn.commit()

        outcome = prefilter.run_prefilter(conn, now=now, config=_test_config())
        conn.commit()

        assert outcome.status == "ok"
        assert outcome.counts["evaluated"] == 6
        assert outcome.counts["kept"] == 2
        assert outcome.counts["skipped"] == 4
        assert outcome.counts["by_rule"] == {
            "skipped:recency": 1,
            "kept:symbol": 1,
            "skipped:dedupe": 1,
            "kept:score": 1,
            "skipped:score": 2,
        }

        expected = {
            "stale": ("skipped", "recency"),
            "symbol": ("kept", "symbol"),
            "duplicate": ("skipped", "dedupe"),
            "keyword": ("kept", "score"),
            "low": ("skipped", "score"),
            "negative": ("skipped", "score"),
        }
        for url_hash, (decision, rule) in expected.items():
            verdict = prefilter.get_verdict(conn, url_hash)
            assert verdict is not None
            assert (verdict["decision"], verdict["rule"]) == (decision, rule)
            assert verdict["rule_set_version"] == "test-v1"

        symbol_reasons = json.loads(
            prefilter.get_verdict(conn, "symbol")["reasons_json"]
        )
        assert symbol_reasons["symbols"] == ["PKOBP"]
        keyword_reasons = json.loads(
            prefilter.get_verdict(conn, "keyword")["reasons_json"]
        )
        assert set(keyword_reasons["keywords"]) == {"inflacj", "stop"}

        triage = prefilter.articles_for_triage(conn)
        assert [row["url_hash"] for row in triage] == ["symbol", "keyword"]
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0

        # Re-running is idempotent (upsert, same row count and verdicts).
        again = prefilter.run_prefilter(conn, now=now, config=_test_config())
        conn.commit()
        assert again.counts == outcome.counts
        assert conn.execute("SELECT COUNT(*) FROM prefilter_verdicts").fetchone()[0] == 6
    finally:
        conn.close()


def test_prefilter_config_is_loaded_and_applied(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        low = _source(conn, "low_source")
        _article(
            conn,
            "keyword",
            low,
            "Inflacja i stopy procentowe w Polsce",
            collected_at=now,
            published_at=now - timedelta(minutes=10),
        )
        conn.commit()
        conn.execute(
            "INSERT INTO settings (key, value_json, updated_at) VALUES ('prefilter_config', ?, ?)",
            (
                json.dumps(
                    {
                        "version": "owner-v2",
                        "min_score": 0.95,
                        "source_weights": {"low_source": 0.1},
                        "keyword_weights": {"inflacj": 0.4, "stop": 0.2},
                    }
                ),
                now.isoformat(),
            ),
        )
        conn.commit()

        config = prefilter.load_prefilter_config(conn)
        assert config.version == "owner-v2"
        assert config.min_score == 0.95
        outcome = prefilter.run_prefilter(conn, now=now)
        conn.commit()
        assert outcome.counts["rule_set_version"] == "owner-v2"
        assert prefilter.get_verdict(conn, "keyword")["decision"] == "skipped"

        conn.execute(
            "UPDATE settings SET value_json = ? WHERE key = 'prefilter_config'",
            (json.dumps({"min_score": 2.0}),),
        )
        conn.commit()
        with pytest.raises(prefilter.PrefilterConfigError):
            prefilter.load_prefilter_config(conn)
        conn.execute(
            "UPDATE settings SET value_json = 'not-json' WHERE key = 'prefilter_config'"
        )
        conn.commit()
        with pytest.raises(prefilter.PrefilterConfigError):
            prefilter.load_prefilter_config(conn)
    finally:
        conn.close()


def test_prefilter_job_registered():
    jobs = default_jobs()
    spec = jobs["prefilter"]
    assert spec.func is prefilter.collect_prefilter_job
    trigger = build_trigger(spec)
    assert trigger.interval.total_seconds() == 3600
    assert trigger.jitter == 120
