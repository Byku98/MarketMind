"""Triage tier guards (Phase 3.2, #29): budget gateway cost logging, batched
cheap-model calls, strict response validation, kept-only gate, triage cursor,
no direct LLM client imports outside budget.py."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.ai import budget, prefilter, triage
from app.ai.budget import LlmBudget, LlmCallError, LlmNotConfiguredError
from app.config.settings import Settings
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "triage.db")
    apply_migrations(conn)
    return conn


def _settings(monkeypatch, **overrides) -> Settings:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_ADMIN_PASSWORD", "x")
    monkeypatch.setenv("SECRET_MASTER_KEY", "test-master-key-0123456789abcdef")
    values = {
        "LLM_BASE_URL": "https://llm.test/v1",
        "LLM_API_KEY": "SECRET-LLM-KEY",
        "LLM_MODEL_TRIAGE": "cheap-triage-model",
        "LLM_PRICE_INPUT_PER_MTOK": "0.15",
        "LLM_PRICE_OUTPUT_PER_MTOK": "0.60",
    }
    values.update(overrides)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    for key in ("LLM_PROVIDER", "LLM_MODEL_SYNTH", "LLM_MODEL_CONFIG"):
        monkeypatch.delenv(key, raising=False)
    return Settings(_env_file=None)


def _source(conn, name: str = "good_source") -> int:
    cur = conn.execute(
        "INSERT INTO sources (kind, name, url, active) VALUES ('rss', ?, 'https://x.test/rss', 1)",
        (name,),
    )
    return int(cur.lastrowid)


def _article(conn, url_hash: str, source_id: int, title: str, *, when: datetime, content: str = "treść") -> None:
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


def test_budget_gateway_logs_tokens_and_cost(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        settings = _settings(monkeypatch)
        seen: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            seen.append(
                {
                    "path": request.url.path,
                    "auth": request.headers.get("authorization"),
                    "model": body["model"],
                    "messages": body["messages"],
                }
            )
            return httpx.Response(
                200,
                json={
                    "model": "cheap-triage-model-2026",
                    "choices": [{"message": {"content": "hello"}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        gw = LlmBudget(conn, settings, client=client)
        response = gw.chat(
            task="triage",
            model=settings.llm_model_triage or "",
            messages=[{"role": "user", "content": "hi"}],
        )
        assert response.content == "hello"
        assert response.model == "cheap-triage-model-2026"
        assert response.tokens_in == 100 and response.tokens_out == 50
        assert response.cost_est == "0.000045"

        assert seen[0]["path"] == "/v1/chat/completions"
        assert seen[0]["auth"] == "Bearer SECRET-LLM-KEY"
        assert seen[0]["model"] == "cheap-triage-model"
        row = conn.execute("SELECT * FROM llm_calls").fetchone()
        assert row["task"] == "triage"
        assert row["model"] == "cheap-triage-model-2026"
        assert (row["tokens_in"], row["tokens_out"]) == (100, 50)
        assert row["cost_est"] == "0.000045"
        assert "SECRET-LLM-KEY" not in json.dumps(dict(row))

        # Provider usage cost overrides the price fallback.
        def cost_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0.0012},
                },
            )

        client2 = httpx.Client(transport=httpx.MockTransport(cost_handler))
        gw2 = LlmBudget(conn, settings, client=client2)
        r2 = gw2.chat(
            task="triage",
            model="cheap-triage-model",
            messages=[{"role": "user", "content": "x"}],
        )
        assert r2.cost_est == "0.0012"
    finally:
        conn.close()


def test_budget_errors_log_and_never_leak_key(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        settings = _settings(monkeypatch)

        def err_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="server error")

        client = httpx.Client(transport=httpx.MockTransport(err_handler))
        gw = LlmBudget(conn, settings, client=client)
        with pytest.raises(LlmCallError, match="HTTP 500") as exc_info:
            gw.chat(task="triage", model="m", messages=[])
        assert "SECRET-LLM-KEY" not in str(exc_info.value)
        row = conn.execute("SELECT * FROM llm_calls").fetchone()
        assert (row["task"], row["tokens_in"], row["tokens_out"], row["cost_est"]) == (
            "triage",
            0,
            0,
            None,
        )

        def boom(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connect failed with SECRET-LLM-KEY")

        client2 = httpx.Client(transport=httpx.MockTransport(boom))
        gw2 = LlmBudget(conn, settings, client=client2)
        with pytest.raises(LlmCallError, match="ConnectError") as exc2:
            gw2.chat(task="triage", model="m", messages=[])
        assert "SECRET-LLM-KEY" not in str(exc2.value)

        missing = _settings(monkeypatch, LLM_API_KEY="")
        with pytest.raises(LlmNotConfiguredError):
            LlmBudget(conn, missing).chat(task="triage", model="m", messages=[])
    finally:
        conn.close()


def _set_prefilter_config(conn, version: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value_json, updated_at) VALUES ('prefilter_config', ?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value_json = excluded.value_json",
        (
            json.dumps(
                {
                    "version": version,
                    "max_age_hours": 24,
                    "min_score": 0.5,
                    "default_source_weight": 0.05,
                    "source_weights": {"good_source": 1.0},
                    "dedupe_window_hours": 48,
                    "batch_limit": 100,
                }
            ),
            "2026-12-31T12:00:00+00:00",
        ),
    )
    conn.commit()


def test_run_triage_batches_kept_articles_and_stores_ratings(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        source = _source(conn)
        low = _source(conn, "low_source")
        for i in range(3):
            _article(
                conn,
                f"kept-{i}",
                source,
                f"Tytuł giełdowy numer {i}",
                when=now - timedelta(minutes=30 - i * 5),
            )
        _article(conn, "skipped", low, "Poradnik ogrodniczy", when=now - timedelta(minutes=2))
        conn.commit()
        _set_prefilter_config(conn, "triage-test-v1")
        config = prefilter.load_prefilter_config(conn)
        prefilter.run_prefilter(conn, now=now, config=config)
        conn.commit()
        settings = _settings(monkeypatch)

        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            assert body["model"] == "cheap-triage-model"
            user_payload = json.loads(body["messages"][1]["content"])
            hashes = [a["url_hash"] for a in user_payload["articles"]]
            calls.append(len(hashes))
            items = [
                {
                    "url_hash": h,
                    "relevance": 0.8,
                    "sentiment": -0.2,
                    "actionability": 0.6,
                    "reason": "wyniki spółki",
                }
                for h in hashes
            ]
            return httpx.Response(
                200,
                json={
                    "model": "cheap-triage-model",
                    "choices": [{"message": {"content": json.dumps({"items": items})}}],
                    "usage": {"prompt_tokens": 200, "completion_tokens": 40},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = triage.run_triage(
            conn,
            settings=settings,
            client=client,
            now=now,
            batch_size=2,
        )

        assert outcome.status == "ok"
        assert calls == [2, 1]
        assert outcome.counts["batches"] == 2
        assert outcome.counts["articles"] == 3
        assert outcome.counts["tokens_in"] == 400
        assert outcome.counts["tokens_out"] == 80
        assert outcome.counts["cost_est"] == "0.000108"
        assert conn.execute("SELECT COUNT(*) FROM llm_calls WHERE task='triage'").fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM llm_calls WHERE cost_est IS NOT NULL"
        ).fetchone()[0] == 2

        for i in range(3):
            row = conn.execute(
                "SELECT triage_json FROM articles WHERE url_hash = ?", (f"kept-{i}",)
            ).fetchone()
            stored = json.loads(row["triage_json"])
            assert stored["prompt_version"] == triage.TRIAGE_PROMPT_VERSION
            assert stored["model"] == "cheap-triage-model"
            assert (stored["relevance"], stored["sentiment"], stored["actionability"]) == (
                0.8,
                -0.2,
                0.6,
            )
            assert stored["reason"] == "wyniki spółki"
        skipped_row = conn.execute(
            "SELECT triage_json FROM articles WHERE url_hash = 'skipped'"
        ).fetchone()
        assert skipped_row["triage_json"] is None
        # All kept articles marked triaged -> no pending work left.
        assert prefilter.articles_for_triage(
            conn, now=now, config=config
        ) == []
    finally:
        conn.close()


def test_run_triage_rejects_bad_model_output_and_no_config_when_empty(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        empty = triage.run_triage(
            conn, settings=_settings(monkeypatch, LLM_API_KEY=""), now=now
        )
        assert empty.status == "ok"
        assert empty.counts["batches"] == 0
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0

        source = _source(conn)
        _article(conn, "a1", source, "Tytuł artykułu giełdowego", when=now - timedelta(minutes=5))
        conn.commit()
        _set_prefilter_config(conn, "triage-test-v2")
        config = prefilter.load_prefilter_config(conn)
        prefilter.run_prefilter(conn, now=now, config=config)
        conn.commit()
        settings = _settings(monkeypatch)

        def bad_output(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"items": []}'}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(bad_output))
        with pytest.raises(triage.TriageResponseError, match="missing"):
            triage.run_triage(conn, settings=settings, client=client, now=now)
        # Cost was logged, article remains untriaged for retry.
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 1
        assert prefilter.articles_for_triage(conn, now=now, config=config)[0]["url_hash"] == "a1"
    finally:
        conn.close()


def test_triage_module_does_not_talk_to_llm_directly():
    tree = ast.parse(Path(triage.__file__).read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    forbidden = ("openai", "anthropic", "httpx", "requests")
    for name in imported:
        assert not any(part in name.lower() for part in forbidden), name
    # budget.py is the gateway and is the only module allowed to import httpx
    budget_tree = ast.parse(Path(budget.__file__).read_text(encoding="utf-8"))
    budget_imports = [
        (node.names[0].name if isinstance(node, ast.Import) else node.module)
        for node in ast.walk(budget_tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    assert "httpx" in budget_imports


def test_triage_job_registered():
    jobs = default_jobs()
    spec = jobs["triage"]
    assert spec.func is triage.collect_triage_job
    trigger = build_trigger(spec)
    assert trigger.interval.total_seconds() == 3600
    assert trigger.jitter == 180
