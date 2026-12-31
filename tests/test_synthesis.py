"""Synthesis tier guards (Phase 3.3, #30): strong model sees triaged-only
inputs, market summary + watchlist company analysis from live Phase 2 data,
prompt template version, content-hash cache with TTL, budget cost logging,
validation errors, watchlist resolution, job registration."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.ai import budget, prefilter, synthesis, triage  # noqa: F401
from app.ai.budget import LlmNotConfiguredError
from app.ai.synthesis import (
    SYNTHESIS_PROMPT_VERSION,
    SynthesisConfigError,
    get_latest_synthesis,
    resolve_watchlist,
    run_synthesis,
)
from app.config.settings import Settings
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger
from app.symbols.registry import upsert_symbol
from app.symbols.seed import seed_catalog


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "synthesis.db")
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
        "LLM_MODEL_SYNTH": "strong-synth-model",
        "LLM_PRICE_INPUT_PER_MTOK": "0.15",
        "LLM_PRICE_OUTPUT_PER_MTOK": "0.60",
    }
    values.update(overrides)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    for key in ("LLM_PROVIDER", "LLM_MODEL_CONFIG"):
        monkeypatch.delenv(key, raising=False)
    return Settings(_env_file=None)


def _seed_market_data(conn, now: datetime) -> None:
    source_id = int(
        conn.execute(
            "INSERT INTO sources (kind, name, url, active) VALUES ('rss', 'bankier', 'https://x.test/rss', 1)"
        ).lastrowid
    )
    when = now - timedelta(hours=2)
    conn.execute(
        """
        INSERT INTO articles
            (url_hash, source_id, title, url, published_at, collected_at,
             summary, content, triage_json)
        VALUES ('a1', ?, 'PKO BP zyskuje po wynikach', 'https://x.test/a1', ?, ?, ?, ?, ?)
        """,
        (
            source_id,
            when.isoformat(timespec="seconds"),
            when.isoformat(timespec="seconds"),
            "PKO BP podniósł prognozę",
            "PKO BP podniósł prognozę wyników na 2027 rok",
            json.dumps({"relevance": 0.9, "sentiment": 0.6, "actionability": 0.7, "reason": "wyniki"}),
        ),
    )
    conn.execute(
        """
        INSERT INTO articles
            (url_hash, source_id, title, url, published_at, collected_at,
             summary, content, triage_json)
        VALUES ('a2', ?, 'Inflacja w Polsce hamuje', 'https://x.test/a2', ?, ?, ?, ?, ?)
        """,
        (
            source_id,
            when.isoformat(timespec="seconds"),
            when.isoformat(timespec="seconds"),
            "Inflacja spada",
            "Inflacja w Polsce hamuje, stopy bez zmian",
            json.dumps({"relevance": 0.7, "sentiment": -0.2, "actionability": 0.4, "reason": "makro"}),
        ),
    )
    # Unfiltered/untriaged article must never reach the strong-model prompt.
    conn.execute(
        """
        INSERT INTO articles
            (url_hash, source_id, title, url, published_at, collected_at,
             summary, content, triage_json)
        VALUES ('raw', ?, 'Sekretny surowy artykuł', 'https://x.test/raw', ?, ?, 'raw', 'raw', NULL)
        """,
        (
            source_id,
            when.isoformat(timespec="seconds"),
            when.isoformat(timespec="seconds"),
        ),
    )
    stock = upsert_symbol(conn, "PKOBP", "GPW", name="PKO BP", asset_class="stock", currency="PLN")
    index = upsert_symbol(conn, "WIG20", "GPW", asset_class="index", currency="PLN")
    conn.execute(
        "INSERT INTO prices (ticker, exchange, date, close, currency, source) VALUES ('PKOBP', 'GPW', '2026-12-30', '108.84', 'PLN', 'gpw_xls')"
    )
    conn.execute(
        "INSERT INTO prices (ticker, exchange, date, close, currency, source) VALUES ('WIG20', 'GPW', '2026-12-30', '2450.5', 'PLN', 'gpw_xls')"
    )
    version = prefilter.DEFAULT_PREFILTER_CONFIG.version
    for url_hash in ("a1", "a2"):
        conn.execute(
            """
            INSERT INTO prefilter_verdicts
                (url_hash, rule_set_version, decision, rule, score, decided_at)
            VALUES (?, ?, 'kept', 'score', '0.8000', ?)
            """,
            (url_hash, version, now.isoformat(timespec="seconds")),
        )
    conn.execute(
        "INSERT INTO fx_rates (date, base, quote, rate, source) VALUES ('2026-12-30', 'USD', 'PLN', '4.1821', 'nbp')"
    )
    conn.execute(
        "INSERT INTO fx_rates (date, base, quote, rate, source) VALUES ('2026-12-30', 'EUR', 'PLN', '4.4368', 'nbp')"
    )
    conn.commit()
    assert stock and index


def test_run_synthesis_generates_and_caches_market_and_company(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        _seed_market_data(conn, now)
        settings = _settings(monkeypatch)
        seen: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            system = body["messages"][0]["content"]
            kind = "market" if "Polish-market summary" in system else "company"
            payload = json.loads(body["messages"][1]["content"])
            seen.append({"kind": kind, "payload": payload, "model": body["model"]})
            if kind == "market":
                content = {
                    "text": "Rynek w spokojnym nastroju",
                    "key_points": ["WIG20 stabilnie"],
                    "risks": ["Czynnik zewnętrzny"],
                }
            else:
                content = {
                    "text": "PKO BP z dobrą prognozą",
                    "key_points": ["Prognoza wyników w górę"],
                    "risks": ["Ryzyko regulacyjne"],
                }
            return httpx.Response(
                200,
                json={
                    "model": "strong-synth-model-2026",
                    "choices": [{"message": {"content": json.dumps(content)}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = run_synthesis(
            conn,
            settings=settings,
            client=client,
            now=now,
            watchlist=["PKOBP"],
        )

        assert outcome.status == "ok"
        assert outcome.counts["calls"] == 2
        assert outcome.counts["cache_hits"] == 0
        assert outcome.counts["market"]["status"] == "generated"
        assert outcome.counts["companies"]["PKOBP"]["status"] == "generated"
        assert outcome.counts["tokens_in"] == 200
        assert outcome.counts["tokens_out"] == 100
        assert outcome.counts["cost_est"] == "0.00009"
        assert outcome.counts["prompt_version"] == SYNTHESIS_PROMPT_VERSION

        assert [item["model"] for item in seen] == ["strong-synth-model", "strong-synth-model"]
        market_payload = next(item["payload"] for item in seen if item["kind"] == "market")
        market_titles = [a["title"] for a in market_payload["articles"]]
        assert "PKO BP zyskuje po wynikach" in market_titles
        assert "Inflacja w Polsce hamuje" in market_titles
        assert "Sekretny surowy artykuł" not in market_titles
        assert market_payload["market_data"]["indices"] == {"WIG20": "2450.5"}
        assert market_payload["market_data"]["fx_pln"] == {"EUR": "4.4368", "USD": "4.1821"}

        company_payload = next(item["payload"] for item in seen if item["kind"] == "company")
        assert company_payload["symbol"]["ticker"] == "PKOBP"
        assert company_payload["symbol"]["asset_class"] == "stock"
        assert company_payload["prices"][0]["close"] == "108.84"
        assert [a["title"] for a in company_payload["articles"]] == ["PKO BP zyskuje po wynikach"]

        rows = conn.execute("SELECT * FROM synthesis_outputs ORDER BY kind").fetchall()
        assert [(r["kind"], r["subject"], r["prompt_version"]) for r in rows] == [
            ("company", "PKOBP", SYNTHESIS_PROMPT_VERSION),
            ("market", "market", SYNTHESIS_PROMPT_VERSION),
        ]
        assert rows[0]["expires_at"] == "2026-12-31T18:00:00+00:00"
        assert conn.execute(
            "SELECT COUNT(*) FROM llm_calls WHERE task = 'synthesis' AND cost_est IS NOT NULL"
        ).fetchone()[0] == 2
        stored_market = get_latest_synthesis(conn, "market", "market", now=now)
        assert stored_market is not None
        assert stored_market["output"]["text"] == "Rynek w spokojnym nastroju"
        assert stored_market["output"]["key_points"] == ["WIG20 stabilnie"]

        # Same input within TTL -> cache hit, zero model calls/cost.
        again = run_synthesis(
            conn, settings=settings, client=client, now=now + timedelta(hours=1), watchlist=["PKOBP"]
        )
        assert again.counts["calls"] == 0
        assert again.counts["cache_hits"] == 2
        assert again.counts["market"]["status"] == "cached"
        assert again.counts["companies"]["PKOBP"]["status"] == "cached"
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 2

        # New triaged article changes input hash -> regenerate both? market changes;
        # company input changes only if symbol mentioned.
        conn.execute(
            """
            INSERT INTO articles
                (url_hash, source_id, title, url, published_at, collected_at,
                 summary, content, triage_json)
            SELECT 'a3', id, 'PKO BP nowy raport', 'https://x.test/a3', ?, ?, 'x', 'PKO BP nowy raport', ?
            FROM sources WHERE name='bankier'
            """,
            (
                now.isoformat(timespec="seconds"),
                now.isoformat(timespec="seconds"),
                json.dumps({"relevance": 0.95, "sentiment": 0.4, "actionability": 0.8, "reason": "nowy"}),
            ),
        )
        conn.execute(
            """
            INSERT INTO prefilter_verdicts
                (url_hash, rule_set_version, decision, rule, score, decided_at)
            VALUES ('a3', ?, 'kept', 'score', '0.9500', ?)
            """,
            (
                prefilter.DEFAULT_PREFILTER_CONFIG.version,
                now.isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
        updated = run_synthesis(
            conn, settings=settings, client=client, now=now + timedelta(hours=2), watchlist=["PKOBP"]
        )
        assert updated.counts["calls"] == 2
        assert updated.counts["cache_hits"] == 0

        # After TTL expires, cache misses and regenerates.
        expired = run_synthesis(
            conn, settings=settings, client=client, now=now + timedelta(hours=8), watchlist=["PKOBP"]
        )
        assert expired.counts["calls"] == 2
        assert conn.execute("SELECT COUNT(*) FROM synthesis_outputs").fetchone()[0] == 2
        assert get_latest_synthesis(conn, "market", "market", now=now + timedelta(hours=8)) is not None
    finally:
        conn.close()


def test_run_synthesis_skips_empty_and_requires_config_only_for_work(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        settings = _settings(monkeypatch, LLM_MODEL_SYNTH="", LLM_API_KEY="")
        empty = run_synthesis(conn, settings=settings, now=now)
        assert empty.status == "ok"
        assert empty.counts["market"]["status"] == "skipped"
        assert empty.counts["calls"] == 0
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0

        _seed_market_data(conn, now)
        with pytest.raises(LlmNotConfiguredError):
            run_synthesis(conn, settings=settings, now=now, watchlist=["PKOBP"])
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0
    finally:
        conn.close()


def test_run_synthesis_rejects_bad_output_without_caching(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        _seed_market_data(conn, now)
        settings = _settings(monkeypatch)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"text": ""}'}}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 10},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = run_synthesis(
            conn, settings=settings, client=client, now=now, watchlist=["PKOBP"]
        )
        assert outcome.status == "partial"
        assert outcome.counts["failed"] == 2
        assert outcome.counts["market"]["status"] == "failed"
        assert "SynthesisResponseError" in outcome.counts["market"]["reason"]
        assert outcome.counts["companies"]["PKOBP"]["status"] == "failed"
        assert conn.execute("SELECT COUNT(*) FROM synthesis_outputs").fetchone()[0] == 0
        # Failed calls are still in the cost ledger.
        assert conn.execute("SELECT COUNT(*) FROM llm_calls WHERE task='synthesis'").fetchone()[0] == 2
    finally:
        conn.close()


def test_watchlist_resolution_and_validation(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        stock = upsert_symbol(conn, "PKOBP", "GPW", asset_class="stock")
        conn.execute(
            "INSERT INTO portfolios (source, external_id, name, base_currency, last_synced_at) "
            "VALUES ('myfund', 'W1', 'W1', 'PLN', '2026-12-31T10:00:00+00:00')"
        )
        pid = conn.execute("SELECT id FROM portfolios").fetchone()["id"]
        conn.execute(
            "INSERT INTO holdings (portfolio_id, ticker, units, as_of) VALUES (?, 'PKOBP', '10', '2026-12-31')",
            (pid,),
        )
        conn.commit()
        assert resolve_watchlist(conn, None) == ["PKOBP"]
        assert resolve_watchlist(conn, [" pkobp ", "PKOBP", "kghm"]) == ["PKOBP", "KGHM"]
        assert stock

        conn.execute(
            "INSERT INTO settings (key, value_json, updated_at) VALUES ('synthesis_watchlist', ?, ?)",
            (json.dumps(["kghm", "pzu"]), now.isoformat()),
        )
        conn.commit()
        assert resolve_watchlist(conn, None) == ["KGHM", "PZU"]
        conn.execute(
            "UPDATE settings SET value_json = 'not-json' WHERE key = 'synthesis_watchlist'"
        )
        conn.commit()
        with pytest.raises(SynthesisConfigError):
            resolve_watchlist(conn, None)
    finally:
        conn.close()


def test_market_input_uses_headline_indices_from_real_seed_and_gpw_date(tmp_path):
    conn = _conn(tmp_path)
    try:
        seed_catalog(conn)
        conn.commit()
        # Fresher price row from another source must not blank the GPW index map.
        conn.execute(
            "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
            "VALUES ('WIG20', 'GPW', '2027-01-01', '9999', 'PLN', 'other_source')"
        )
        for ticker, close in (
            ("WIG20", "2500.1"),
            ("SWIG80", "4200.2"),
            ("GPWB-B1Y3Y", "100.0"),
            ("MWIG40TR", "5000.0"),
        ):
            conn.execute(
                "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
                "VALUES (?, 'GPW', '2026-12-30', ?, 'PLN', 'gpw_xls')",
                (ticker, close),
            )
        conn.commit()
        payload = synthesis._market_input(conn, [])
        assert payload["market_data"]["latest_price_date"] == "2026-12-30"
        assert payload["market_data"]["indices"] == {
            "WIG20": "2500.1",
            "SWIG80": "4200.2",
        }
    finally:
        conn.close()


def test_holdings_watchlist_maps_real_myfund_tickers_with_seed(tmp_path):
    conn = _conn(tmp_path)
    try:
        seed_catalog(conn)
        conn.execute(
            "INSERT INTO portfolios (source, external_id, name, base_currency, last_synced_at) "
            "VALUES ('myfund', 'W1', 'W1', 'PLN', '2026-12-31T10:00:00+00:00')"
        )
        pid = conn.execute("SELECT id FROM portfolios").fetchone()["id"]
        for ticker in ("PKO", "EDO_0436", "UNKNOWN_XYZ", "KGH"):
            conn.execute(
                "INSERT INTO holdings (portfolio_id, ticker, units, as_of) "
                "VALUES (?, ?, '1', '2026-12-31')",
                (pid, ticker),
            )
        conn.commit()
        assert resolve_watchlist(conn, None) == ["KGHM", "PKOBP"]
        # explicit [] disables settings/fallback chain
        assert resolve_watchlist(conn, []) == []
    finally:
        conn.close()


def test_triaged_pool_is_kept_fresh_and_company_pool_not_starved(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        source_id = int(
            conn.execute(
                "INSERT INTO sources (kind, name, url, active) VALUES ('rss', 'bankier', 'https://x.test/rss', 1)"
            ).lastrowid
        )
        upsert_symbol(conn, "PKOBP", "GPW", asset_class="stock", currency="PLN")
        conn.execute(
            "INSERT INTO settings (key, value_json, updated_at) VALUES ('prefilter_config', ?, ?)",
            (
                json.dumps(
                    {
                        "version": "pool-v1",
                        "max_age_hours": 24,
                        "min_score": 0.1,
                        "source_weights": {"bankier": 1.0},
                    }
                ),
                now.isoformat(),
            ),
        )

        def add_article(url_hash: str, title: str, when: datetime, triage_json: str | None) -> None:
            conn.execute(
                """
                INSERT INTO articles
                    (url_hash, source_id, title, url, published_at, collected_at,
                     summary, content, triage_json)
                VALUES (?, ?, ?, ?, ?, ?, 's', ?, ?)
                """,
                (
                    url_hash,
                    source_id,
                    title,
                    f"https://x.test/{url_hash}",
                    when.isoformat(timespec="seconds"),
                    when.isoformat(timespec="seconds"),
                    title,
                    triage_json,
                ),
            )

        triage_hi = json.dumps({"relevance": 0.95, "sentiment": 0, "actionability": 0.5})
        # 22 high-relevance unrelated articles to push company news past top-20.
        for i in range(22):
            add_article(
                f"other-{i:02d}",
                f"Temat ogólny numer {i}",
                now - timedelta(minutes=30 - i),
                triage_hi,
            )
        add_article(
            "pko-low",
            "PKO BP zyskuje po wynikach",
            now - timedelta(minutes=60),
            json.dumps({"relevance": 0.2, "sentiment": 0.5, "actionability": 0.5}),
        )
        add_article(
            "old",
            "PKO BP stary artykuł",
            now - timedelta(hours=100),
            triage_hi,
        )
        add_article(
            "rejected",
            "PKO BP odrzucony przez prefilter",
            now - timedelta(minutes=5),
            triage_hi,
        )
        conn.commit()
        config = prefilter.load_prefilter_config(conn)
        prefilter.run_prefilter(conn, now=now, config=config)
        conn.commit()
        # Simulate rule flip for rejected article (verdict skipped, stale triage_json remains).
        conn.execute(
            "UPDATE prefilter_verdicts SET decision='skipped', rule='score' WHERE url_hash='rejected'"
        )
        conn.commit()

        settings = _settings(monkeypatch)

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            payload = json.loads(body["messages"][1]["content"])
            if "symbol" in payload:
                titles = [a["title"] for a in payload["articles"]]
                assert "PKO BP zyskuje po wynikach" in titles
                content = {"text": "company", "key_points": [], "risks": []}
            else:
                titles = [a["title"] for a in payload["articles"]]
                assert "PKO BP stary artykuł" not in titles
                assert "PKO BP odrzucony przez prefilter" not in titles
                content = {"text": "market", "key_points": [], "risks": []}
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(content)}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = run_synthesis(
            conn, settings=settings, client=client, now=now, watchlist=["PKOBP"]
        )
        assert outcome.status == "ok"
        assert outcome.counts["calls"] == 2
    finally:
        conn.close()


def test_one_failing_subject_does_not_block_others_and_open_tx_raises(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        _seed_market_data(conn, now)
        upsert_symbol(conn, "KGHM", "GPW", asset_class="stock", currency="PLN")
        conn.execute(
            "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
            "VALUES ('KGHM', 'GPW', '2026-12-30', '120.0', 'PLN', 'gpw_xls')"
        )
        conn.commit()
        settings = _settings(monkeypatch)
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            payload = json.loads(body["messages"][1]["content"])
            calls["n"] += 1
            if payload.get("symbol", {}).get("ticker") == "KGHM":
                content = "not json"
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": content}}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {"text": "ok", "key_points": [], "risks": []}
                                )
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = run_synthesis(
            conn,
            settings=settings,
            client=client,
            now=now,
            watchlist=["PKOBP", "KGHM", "UNKNOWN"],
        )
        assert outcome.status == "partial"
        assert outcome.counts["failed"] == 1
        assert outcome.counts["companies"]["PKOBP"]["status"] == "generated"
        assert outcome.counts["companies"]["KGHM"]["status"] == "failed"
        assert outcome.counts["companies"]["UNKNOWN"] == {
            "status": "skipped",
            "reason": "unknown_symbol",
        }
        assert outcome.counts["market"]["status"] == "generated"
        assert calls["n"] == 3
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 3

        # Open transaction contract: LlmBudgetError propagates (not swallowed).
        conn.execute("DELETE FROM synthesis_outputs")  # cache empty, tx open
        assert conn.in_transaction
        with pytest.raises(budget.LlmBudgetError, match="open DB transaction"):
            run_synthesis(
                conn,
                settings=settings,
                client=client,
                now=now + timedelta(hours=1),
                watchlist=["PKOBP"],
            )
        conn.rollback()
    finally:
        conn.close()


def test_explicit_etf_watchlist_produces_company_analysis(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        _seed_market_data(conn, now)
        upsert_symbol(conn, "ETFBW20TR", "GPW", asset_class="etf", currency="PLN")
        conn.execute(
            "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
            "VALUES ('ETFBW20TR', 'GPW', '2026-12-30', '101.5', 'PLN', 'gpw_xls')"
        )
        conn.commit()
        settings = _settings(monkeypatch)
        seen: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            payload = json.loads(body["messages"][1]["content"])
            if "symbol" in payload:
                seen.append(payload["symbol"])
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {"text": "ETF analysis", "key_points": [], "risks": []}
                                )
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = run_synthesis(
            conn, settings=settings, client=client, now=now, watchlist=["ETFBW20TR"]
        )
        assert outcome.status == "ok"
        assert outcome.counts["companies"]["ETFBW20TR"]["status"] == "generated"
        assert seen and seen[0]["ticker"] == "ETFBW20TR"
        assert seen[0]["asset_class"] == "etf"
    finally:
        conn.close()


def test_synthesis_job_registered():
    jobs = default_jobs()
    spec = jobs["synthesis"]
    assert spec.func is synthesis.collect_synthesis_job
    trigger = build_trigger(spec)
    assert trigger.interval.total_seconds() == 3600
    assert trigger.jitter == 300
