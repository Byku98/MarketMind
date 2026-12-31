"""Pre-filter rules engine guards (Phase 3.1, #28): rule verdicts + audit
rows, seed-catalog symbol safety, config-driven overrides/validation,
kept-only triage gate + cursor/freshness, backlog coverage, zero LLM imports."""

from __future__ import annotations

import ast
import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.ai import prefilter
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger
from app.symbols.registry import upsert_symbol
from app.symbols.seed import seed_catalog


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
    published_at: datetime | str | None = None,
    content: str = "",
    content_hash: str | None = None,
) -> None:
    if isinstance(published_at, datetime):
        published_text: str | None = published_at.isoformat(timespec="seconds")
    else:
        published_text = published_at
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
            published_text,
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
        keyword_weights={"inflacja": 0.4, "stopy": 0.2},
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
            "keyword",
            low,
            "Inflacja i stopy procentowe w Polsce",
            collected_at=now - timedelta(minutes=30),
            published_at=now - timedelta(minutes=25),
        )
        _article(
            conn,
            "low",
            low,
            "Poradnik ogrodniczy na wiosnę",
            collected_at=now - timedelta(minutes=20),
            published_at=now - timedelta(minutes=15),
        )
        _article(
            conn,
            "negative",
            low,
            "Krypto poradnik inwestycyjny",
            collected_at=now - timedelta(minutes=15),
            published_at=now - timedelta(minutes=10),
        )
        _article(
            conn,
            "symbol",
            good,
            "PKO BP zyskuje po wynikach",
            collected_at=now - timedelta(minutes=10),
            published_at=now - timedelta(minutes=8),
        )
        _article(
            conn,
            "duplicate",
            good,
            "PKO BP zyskuje po wynikach",
            collected_at=now - timedelta(minutes=5),
            published_at=now - timedelta(minutes=4),
        )
        _article(
            conn,
            "stale",
            good,
            "Stary raport o rynku",
            collected_at=now - timedelta(minutes=2),
            published_at=now - timedelta(hours=48),
        )
        conn.commit()

        outcome = prefilter.run_prefilter(conn, now=now, config=_test_config())
        conn.commit()

        assert outcome.status == "ok"
        assert outcome.counts["evaluated"] == 6
        assert outcome.counts["kept"] == 2
        assert outcome.counts["skipped"] == 4
        assert outcome.counts["by_rule"] == {
            "kept:score": 1,
            "skipped:score": 2,
            "kept:symbol": 1,
            "skipped:dedupe": 1,
            "skipped:recency": 1,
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
        assert set(keyword_reasons["keywords"]) == {"inflacja", "stopy"}

        triage = prefilter.articles_for_triage(conn, now=now, config=_test_config())
        assert [row["url_hash"] for row in triage] == ["keyword", "symbol"]
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0

        # Only pending articles are processed again; no duplicate verdict rows.
        again = prefilter.run_prefilter(conn, now=now, config=_test_config())
        conn.commit()
        assert again.counts["evaluated"] == 0
        assert conn.execute("SELECT COUNT(*) FROM prefilter_verdicts").fetchone()[0] == 6
    finally:
        conn.close()


def test_seed_catalog_symbol_rule_no_false_positives(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        seed_catalog(conn)
        source = _source(conn, "cnbc_top")
        noise_titles = [
            "S&P 500: best start of the year as energy stocks rally",
            "Forex market: dollar strengthens after Fed decision",
            "Company earnings boost investor confidence",
            "Telefon i internet w nowej ofercie",
            "Wigilia na giełdzie: spokojny handel",
            "Krypto poradnik inwestycyjny z reklamą",
        ]
        for i, title in enumerate(noise_titles):
            _article(
                conn,
                f"noise-{i}",
                source,
                title,
                collected_at=now - timedelta(minutes=40 - i),
                published_at=now - timedelta(minutes=35 - i),
            )
        _article(
            conn,
            "real",
            source,
            "PKO BP zyskuje po wynikach",
            collected_at=now,
            published_at=now - timedelta(minutes=1),
        )
        conn.commit()

        outcome = prefilter.run_prefilter(conn, now=now)
        conn.commit()
        assert outcome.counts["kept"] >= 1
        for i in range(len(noise_titles)):
            verdict = prefilter.get_verdict(conn, f"noise-{i}")
            reasons = json.loads(verdict["reasons_json"])
            assert reasons["symbols"] == []
            assert verdict["rule"] != "symbol"
        real = prefilter.get_verdict(conn, "real")
        assert real["decision"] == "kept" and real["rule"] == "symbol"
        assert json.loads(real["reasons_json"])["symbols"] == ["PKOBP"]
    finally:
        conn.close()


def test_symbol_hit_never_bypasses_threshold_or_negative_penalty(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        low = _source(conn, "low_source")
        upsert_symbol(conn, "PKOBP", "GPW", asset_class="stock")
        _article(
            conn,
            "crypto-pko",
            low,
            "PKO BP krypto promocja",
            collected_at=now,
            published_at=now,
        )
        conn.commit()
        prefilter.run_prefilter(conn, now=now, config=_test_config())
        conn.commit()
        verdict = prefilter.get_verdict(conn, "crypto-pko")
        assert (verdict["decision"], verdict["rule"]) == ("skipped", "score")
        reasons = json.loads(verdict["reasons_json"])
        assert reasons["symbols"] == ["PKOBP"]
        assert reasons["negative_keywords"] == ["krypto"]
    finally:
        conn.close()


def test_dedupe_oldest_wins_and_content_hash_is_not_dedupe_key(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        good = _source(conn, "good_source")
        low = _source(conn, "low_source")
        # Oldest copy is the original and must win over the newer copy.
        _article(
            conn,
            "original",
            good,
            "Raport o polskim rynku pracy w grudniu",
            collected_at=now - timedelta(hours=3),
            published_at=now - timedelta(hours=3),
        )
        _article(
            conn,
            "copy",
            good,
            "Raport o polskim rynku pracy w grudniu 2026",
            collected_at=now - timedelta(hours=1),
            published_at=now - timedelta(hours=1),
        )
        # Same mutable content_hash but distinct titles are not duplicates.
        _article(
            conn,
            "hash-a",
            low,
            "Pierwszy inny tytuł artykułu",
            collected_at=now - timedelta(minutes=50),
            published_at=now - timedelta(minutes=50),
            content="same boilerplate body",
            content_hash="fixed-hash",
        )
        _article(
            conn,
            "hash-b",
            low,
            "Drugi zupełnie odmienny nagłówek",
            collected_at=now - timedelta(minutes=40),
            published_at=now - timedelta(minutes=40),
            content="same boilerplate body",
            content_hash="fixed-hash",
        )
        # Digits on both sides and different -> distinct stories, not dedupe.
        _article(
            conn,
            "digits-34",
            good,
            "Inflacja wynosi 34 proc rdr",
            collected_at=now - timedelta(minutes=30),
            published_at=now - timedelta(minutes=30),
        )
        _article(
            conn,
            "digits-38",
            good,
            "Inflacja wynosi 38 proc rdr",
            collected_at=now - timedelta(minutes=20),
            published_at=now - timedelta(minutes=20),
        )
        conn.commit()

        prefilter.run_prefilter(conn, now=now, config=_test_config())
        conn.commit()
        assert prefilter.get_verdict(conn, "original")["decision"] == "kept"
        assert prefilter.get_verdict(conn, "copy")["rule"] == "dedupe"
        assert prefilter.get_verdict(conn, "hash-b")["rule"] != "dedupe"
        assert prefilter.get_verdict(conn, "digits-34")["decision"] == "kept"
        assert prefilter.get_verdict(conn, "digits-38")["rule"] != "dedupe"
        assert prefilter.get_verdict(conn, "digits-38")["decision"] == "kept"
    finally:
        conn.close()


def test_recency_falls_back_to_collected_at_when_published_missing_or_invalid(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        good = _source(conn, "good_source")
        _article(
            conn, "bad-date", good, "Świeży artykuł bez poprawnej daty",
            collected_at=now - timedelta(hours=1),
            published_at="not-a-date",
        )
        _article(
            conn, "old-collected", good, "Bardzo stary artykuł",
            collected_at=now - timedelta(hours=100),
            published_at=None,
        )
        conn.commit()
        prefilter.run_prefilter(conn, now=now, config=_test_config())
        conn.commit()
        assert prefilter.get_verdict(conn, "bad-date")["decision"] == "kept"
        assert prefilter.get_verdict(conn, "old-collected")["rule"] == "recency"
    finally:
        conn.close()


def test_batch_limit_processes_backlog_without_starvation_and_version_refresh(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        good = _source(conn, "good_source")
        for i in range(3):
            _article(
                conn,
                f"a{i}",
                good,
                f"Tytuł artykułu numer {i}",
                collected_at=now - timedelta(minutes=30 - i * 10),
                published_at=now - timedelta(minutes=25 - i * 10),
            )
        conn.commit()
        config = _test_config(batch_limit=1, version="batch-v1")
        counts = [
            prefilter.run_prefilter(conn, now=now, config=config).counts["evaluated"]
            for _ in range(4)
        ]
        conn.commit()
        assert counts == [1, 1, 1, 0]
        assert conn.execute("SELECT COUNT(*) FROM prefilter_verdicts").fetchone()[0] == 3

        config2 = _test_config(batch_limit=10, version="batch-v2")
        refreshed = prefilter.run_prefilter(conn, now=now, config=config2)
        conn.commit()
        assert refreshed.counts["evaluated"] == 3
        versions = {
            r["rule_set_version"]
            for r in conn.execute("SELECT rule_set_version FROM prefilter_verdicts")
        }
        assert versions == {"batch-v2"}
    finally:
        conn.close()


def test_articles_for_triage_freshness_version_and_triaged_cursor(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        good = _source(conn, "good_source")
        _article(
            conn,
            "fresh",
            good,
            "Świeży artykuł giełdowy",
            collected_at=now - timedelta(hours=1),
            published_at=now - timedelta(hours=1),
        )
        conn.commit()
        config = _test_config()
        prefilter.run_prefilter(conn, now=now, config=config)
        conn.commit()
        assert [r["url_hash"] for r in prefilter.articles_for_triage(
            conn, now=now, config=config
        )] == ["fresh"]
        # After max_age_hours the old kept verdict is no longer served.
        assert prefilter.articles_for_triage(
            conn, now=now + timedelta(hours=60), config=config
        ) == []
        # Version change hides old-version verdicts until refreshed.
        other_version = _test_config(version="test-v2")
        assert prefilter.articles_for_triage(
            conn, now=now, config=other_version
        ) == []
        # Triaged cursor.
        assert prefilter.mark_triaged(conn, ["fresh"], now=now) == 1
        assert prefilter.articles_for_triage(conn, now=now, config=config) == []
        assert len(
            prefilter.articles_for_triage(
                conn, now=now, config=config, include_triaged=True
            )
        ) == 1
    finally:
        conn.close()


def test_prefilter_config_merges_maps_and_validates(tmp_path):
    merged = prefilter.prefilter_config_from_dict(
        {"source_weights": {"good_source": 0.9}, "min_score": 0.4}
    )
    assert merged.source_weights["good_source"] == 0.9
    assert merged.source_weights["bankier"] == prefilter.DEFAULT_SOURCE_WEIGHTS["bankier"]
    assert merged.version == prefilter.DEFAULT_RULE_SET_VERSION

    for bad in (
        {"min_score": 2.0},
        {"min_score": -0.1},
        {"max_age_hours": 0},
        {"source_weights": {"x": -0.1}},
        {"source_weights": {"x": math.nan}},
        {"source_weights": {"x": math.inf}},
        {"version": None},
        {"version": ""},
        {"keyword_weights": ["not", "map"]},
    ):
        with pytest.raises(prefilter.PrefilterConfigError):
            prefilter.prefilter_config_from_dict(bad)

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
                        "keyword_weights": {"inflacja": 0.4, "stopy": 0.2},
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
            "UPDATE settings SET value_json = 'not-json' WHERE key = 'prefilter_config'"
        )
        conn.commit()
        with pytest.raises(prefilter.PrefilterConfigError):
            prefilter.load_prefilter_config(conn)
    finally:
        conn.close()


def test_prefilter_imports_no_llm_or_http_client():
    tree = ast.parse(Path(prefilter.__file__).read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    forbidden = ("openai", "anthropic", "httpx", "requests", "budget", "llm")
    for name in imported:
        if "app.scheduler.runner" in name:
            continue
        assert not any(part in name.lower() for part in forbidden), name


def test_prefilter_job_registered():
    jobs = default_jobs()
    spec = jobs["prefilter"]
    assert spec.func is prefilter.collect_prefilter_job
    trigger = build_trigger(spec)
    assert trigger.interval.total_seconds() == 3600
    assert trigger.jitter == 120
