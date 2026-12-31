"""Content cache guards (Phase 3.4, #31): URL-hash summary cache skips
unchanged content (zero model calls on rerun), summarize-on-change, kept-only
selection, per-batch failure isolation, persistent hit-rate stats, validation,
job registration."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.ai import content_cache, prefilter
from app.ai.budget import LlmNotConfiguredError
from app.config.settings import Settings
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "content_cache.db")
    apply_migrations(conn)
    return conn


def _settings(monkeypatch, **overrides) -> Settings:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_ADMIN_PASSWORD", "x")
    monkeypatch.setenv("SECRET_MASTER_KEY", "test-master-key-0123456789abcdef")
    values = {
        "LLM_BASE_URL": "https://llm.test/v1",
        "LLM_API_KEY": "SECRET-LLM-KEY",
        "LLM_MODEL_TRIAGE": "cheap-model",
        "LLM_PRICE_INPUT_PER_MTOK": "0.15",
        "LLM_PRICE_OUTPUT_PER_MTOK": "0.60",
    }
    values.update(overrides)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    for key in ("LLM_PROVIDER", "LLM_MODEL_SYNTH", "LLM_MODEL_CONFIG"):
        monkeypatch.delenv(key, raising=False)
    return Settings(_env_file=None)


def _source(conn) -> int:
    return int(
        conn.execute(
            "INSERT INTO sources (kind, name, url, active) VALUES ('rss', 'bankier', 'https://x.test/rss', 1)"
        ).lastrowid
    )


def _article(
    conn,
    source_id: int,
    url_hash: str,
    title: str,
    content: str,
    *,
    verdict: str = "kept",
    version: str | None = None,
    when: datetime,
) -> None:
    conn.execute(
        """
        INSERT INTO articles
            (url_hash, source_id, title, url, published_at, collected_at, summary, content)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            url_hash,
            source_id,
            title,
            f"https://x.test/{url_hash}",
            when.isoformat(timespec="seconds"),
            when.isoformat(timespec="seconds"),
            content,
            content,
        ),
    )
    conn.execute(
        """
        INSERT INTO prefilter_verdicts
            (url_hash, rule_set_version, decision, rule, score, decided_at)
        VALUES (?, ?, ?, 'score', '0.9000', ?)
        """,
        (
            url_hash,
            version or prefilter.DEFAULT_PREFILTER_CONFIG.version,
            verdict,
            when.isoformat(timespec="seconds"),
        ),
    )


def test_content_cache_summarizes_once_and_skips_unchanged(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        source = _source(conn)
        _article(conn, source, "k1", "Tytuł pierwszy", "Treść pierwsza", when=now - timedelta(minutes=3))
        _article(conn, source, "k2", "Tytuł drugi", "Treść druga", when=now - timedelta(minutes=2))
        _article(
            conn, source, "skipped", "Pominięty", "Treść pominięta",
            verdict="skipped", when=now - timedelta(minutes=1),
        )
        _article(
            conn, source, "oldver", "Stara wersja", "Treść stara",
            version="old-v0", when=now - timedelta(minutes=1),
        )
        conn.commit()
        settings = _settings(monkeypatch)
        seen_batches: list[list[str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            payload = json.loads(body["messages"][1]["content"])
            hashes = [item["url_hash"] for item in payload["articles"]]
            seen_batches.append(hashes)
            items = [{"url_hash": h, "summary": f"streszczenie {h}"} for h in hashes]
            return httpx.Response(
                200,
                json={
                    "model": "cheap-model-2026",
                    "choices": [{"message": {"content": json.dumps({"items": items})}}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        first = content_cache.run_content_cache(
            conn, settings=settings, client=client, now=now
        )

        assert first.status == "ok"
        assert first.counts["candidates"] == 2
        assert first.counts["hits"] == 0
        assert first.counts["misses"] == 2
        assert first.counts["summarized"] == 2
        assert first.counts["batches"] == 1
        assert first.counts["cost_est"] == "0.0000195"
        assert [sorted(batch) for batch in seen_batches] == [["k1", "k2"]]
        assert conn.execute("SELECT COUNT(*) FROM llm_calls WHERE task='summary'").fetchone()[0] == 1
        rows = conn.execute(
            "SELECT url_hash, summary, model, prompt_version FROM content_summaries ORDER BY url_hash"
        ).fetchall()
        assert [
            (r["url_hash"], r["summary"], r["model"], r["prompt_version"]) for r in rows
        ] == [
            ("k1", "streszczenie k1", "cheap-model-2026", content_cache.SUMMARY_PROMPT_VERSION),
            ("k2", "streszczenie k2", "cheap-model-2026", content_cache.SUMMARY_PROMPT_VERSION),
        ]
        stats = content_cache.content_cache_stats(conn)
        assert stats == {
            "entries": 2,
            "hits": 0,
            "misses": 2,
            "runs": 1,
            "hit_rate": 0.0,
            "last_run_at": "2026-12-31T12:00:00+00:00",
        }

        # Unchanged content: all hits, zero model calls, same summaries.
        second = content_cache.run_content_cache(
            conn, settings=settings, client=client, now=now + timedelta(hours=1)
        )
        assert second.counts["candidates"] == 2
        assert second.counts["hits"] == 2
        assert second.counts["misses"] == 0
        assert second.counts["summarized"] == 0
        assert second.counts["batches"] == 0
        assert len(seen_batches) == 1
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 1
        stats2 = content_cache.content_cache_stats(conn)
        assert (stats2["hits"], stats2["misses"], stats2["runs"]) == (2, 2, 2)
        assert stats2["hit_rate"] == 0.5

        # Changed content for one article: only that URL is re-summarized.
        old_hash = conn.execute(
            "SELECT content_hash FROM content_summaries WHERE url_hash = 'k1'"
        ).fetchone()["content_hash"]
        conn.execute(
            "UPDATE articles SET content = 'Zmieniona treść pierwsza' WHERE url_hash = 'k1'"
        )
        conn.commit()
        third = content_cache.run_content_cache(
            conn, settings=settings, client=client, now=now + timedelta(hours=2)
        )
        assert third.counts["hits"] == 1
        assert third.counts["misses"] == 1
        assert third.counts["summarized"] == 1
        assert seen_batches[-1] == ["k1"]
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 2
        row = conn.execute(
            "SELECT summary, content_hash FROM content_summaries WHERE url_hash = 'k1'"
        ).fetchone()
        assert row["summary"] == "streszczenie k1"
        assert row["content_hash"] == hashlib.sha256(
            "Zmieniona treść pierwsza".encode()
        ).hexdigest()
        assert row["content_hash"] != old_hash
        stats3 = content_cache.content_cache_stats(conn)
        assert (stats3["hits"], stats3["misses"], stats3["entries"]) == (3, 3, 2)

        # Bumped prompt version invalidates hits even when content is unchanged.
        monkeypatch.setattr(content_cache, "SUMMARY_PROMPT_VERSION", "summary-v2")
        fourth = content_cache.run_content_cache(
            conn, settings=settings, client=client, now=now + timedelta(hours=3)
        )
        assert fourth.counts["hits"] == 0
        assert fourth.counts["misses"] == 2
        assert fourth.counts["summarized"] == 2
        assert sorted(seen_batches[-1]) == ["k1", "k2"]
        versions = {
            r["prompt_version"]
            for r in conn.execute("SELECT prompt_version FROM content_summaries")
        }
        assert versions == {"summary-v2"}
    finally:
        conn.close()


def test_content_cache_batch_failure_isolation_and_config(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        source = _source(conn)
        _article(conn, source, "a1", "Tytuł A", "Treść A", when=now - timedelta(minutes=2))
        _article(conn, source, "a2", "Tytuł B", "Treść B", when=now - timedelta(minutes=1))
        conn.commit()
        settings = _settings(monkeypatch, LLM_API_KEY="")
        with pytest.raises(LlmNotConfiguredError):
            content_cache.run_content_cache(conn, settings=settings, now=now)
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0

        settings = _settings(monkeypatch)
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            hashes = [
                item["url_hash"]
                for item in json.loads(body["messages"][1]["content"])["articles"]
            ]
            calls["n"] += 1
            if calls["n"] == 2:
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": '{"items": []}'}}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                    },
                )
            items = [{"url_hash": h, "summary": f"sum {h}"} for h in hashes]
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps({"items": items})}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = content_cache.run_content_cache(
            conn, settings=settings, client=client, now=now, batch_size=1
        )
        assert outcome.status == "partial"
        assert outcome.counts["batches"] == 1
        assert outcome.counts["failed_batches"] == 1
        assert outcome.counts["summarized"] == 1
        assert outcome.counts["tokens_in"] == 20
        assert outcome.counts["tokens_out"] == 10
        assert outcome.counts["cost_est"] == "0.000009"
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM content_summaries").fetchone()[0] == 1
        stats = content_cache.content_cache_stats(conn)
        assert stats["misses"] == 1  # only successful cache fills counted as misses

        # Empty candidates works without LLM config.
        conn2 = _conn(tmp_path / "empty")
        try:
            empty = content_cache.run_content_cache(
                conn2, settings=_settings(monkeypatch, LLM_API_KEY=""), now=now
            )
            assert empty.status == "ok"
            assert empty.counts["candidates"] == 0
            assert empty.counts["summarized"] == 0
        finally:
            conn2.close()
    finally:
        conn.close()


def test_parse_summary_response_validates_structure():
    fenced = '```json\n{"items":[{"url_hash":"a","summary":"  ok  "}]}\n```'
    assert content_cache.parse_summary_response(fenced, ["a"]) == {"a": "ok"}
    for bad in (
        "no json",
        "[]",
        "{}",
        '{"items":[]}',
        '{"items":[{"url_hash":"x","summary":"y"}]}',
        '{"items":[{"url_hash":"a","summary":""}]}',
        '{"items":[{"url_hash":"a","summary":"x"},{"url_hash":"a","summary":"y"}]}',
    ):
        with pytest.raises(content_cache.ContentCacheResponseError):
            content_cache.parse_summary_response(bad, ["a"])


def test_content_cache_scans_all_kept_articles_no_starvation(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        source = _source(conn)
        count = 205
        for i in range(count):
            _article(
                conn,
                source,
                f"item-{i:03d}",
                f"Tytuł {i}",
                f"Treść artykułu numer {i}",
                when=now - timedelta(minutes=count - i),
            )
        conn.commit()
        settings = _settings(monkeypatch)

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            hashes = [
                item["url_hash"]
                for item in json.loads(body["messages"][1]["content"])["articles"]
            ]
            items = [{"url_hash": h, "summary": f"sum {h}"} for h in hashes]
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps({"items": items})}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = content_cache.run_content_cache(
            conn,
            settings=settings,
            client=client,
            now=now,
            batch_size=count,
        )
        assert outcome.status == "ok"
        assert outcome.counts["candidates"] == count
        assert outcome.counts["summarized"] == count
        assert conn.execute("SELECT COUNT(*) FROM content_summaries").fetchone()[0] == count
    finally:
        conn.close()


def test_content_cache_job_registered():
    jobs = default_jobs()
    spec = jobs["content_cache"]
    assert spec.func is content_cache.collect_content_cache_job
    trigger = build_trigger(spec)
    assert trigger.interval.total_seconds() == 3600
    assert trigger.jitter == 240
