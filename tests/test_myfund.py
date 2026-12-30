"""myfund REST client + sync guards (Phase 2.3, #13): key redaction, logical
status errors, hostile number parsing, holdings snapshot idempotency, wallet
failure isolation, scheduled job registration."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.collectors import myfund
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "myfund.db")
    apply_migrations(conn)
    return conn


def _client_with(handler, key="SECRET-KEY"):
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    return myfund.MyFundClient(key, client=http_client, base_url="https://myfund.test/API/v1")


def test_client_sends_query_auth_and_never_leaks_key():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("getPortfele.php"):
            return httpx.Response(200, json={"status": {"code": "0"}, "portfele": [{"nazwa": "W1", "id": "1"}]})
        if request.url.path.endswith("getPortfel.php"):
            return httpx.Response(
                200,
                json={"status": {"code": "0", "text": "OK!"}, "portfel": {"waluta": "PLN"}, "tickers": {}},
            )
        return httpx.Response(404)

    client = _client_with(handler)
    try:
        wallets = client.list_portfolios()
        assert wallets == [{"nazwa": "W1", "id": "1"}]
        data = client.get_portfolio("W1")
        assert data["portfel"]["waluta"] == "PLN"
        summary = client.get_portfolio_summary("W1")
        assert summary == {"waluta": "PLN"}
    finally:
        client._client.close()

    assert len(seen) == 3
    for request in seen:
        assert request.url.params["apiKey"] == "SECRET-KEY"
        assert request.url.params["format"] == "json"
        assert request.url.path.startswith("/API/v1/")
    assert seen[1].url.params["portfel"] == "W1"
    assert seen[2].url.params["scope"] == "portfel"


def test_client_logical_and_transport_errors_redact_key():
    def logical_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"status": {"code": "7", "text": "Portfel nie został znaleziony!"}}
        )

    client = _client_with(logical_error)
    try:
        with pytest.raises(myfund.MyFundApiError) as exc_info:
            client.get_portfolio("BAD")
    finally:
        client._client.close()
    assert exc_info.value.code == "7"
    assert "SECRET-KEY" not in str(exc_info.value)

    def transport_boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"connect failed for {request.url}")

    client = _client_with(transport_boom)
    try:
        with pytest.raises(myfund.MyFundError) as exc_info2:
            client.list_portfolios()
    finally:
        client._client.close()
    assert "SECRET-KEY" not in str(exc_info2.value)
    assert "apiKey" not in str(exc_info2.value)


def test_parse_myfund_number_handles_hostile_strings():
    assert myfund.parse_myfund_number(" +1&nbsp;234,50 ") == "1234.50"
    assert myfund.parse_myfund_number("1 234,56") == "1234.56"
    assert myfund.parse_myfund_number("1,234.56") == "1234.56"
    assert myfund.parse_myfund_number("-12.5") == "-12.5"
    assert myfund.parse_myfund_number("") is None
    assert myfund.parse_myfund_number(None) is None
    with pytest.raises(myfund.MyFundParseError):
        myfund.parse_myfund_number("abc")


class _FakeClient:
    def __init__(self, portfolios: dict[str, dict], fail_on: str | None = None) -> None:
        self.portfolios = portfolios
        self.fail_on = fail_on

    def list_portfolios(self) -> list[dict]:
        return [{"nazwa": name} for name in self.portfolios]

    def get_portfolio(self, name: str, *, scope: str | None = None) -> dict:
        if name == self.fail_on:
            raise myfund.MyFundError("mock wallet failure")
        return self.portfolios[name]


def test_sync_myfund_stores_holdings_snapshots_idempotently(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
        fake = _FakeClient(
            {
                "W1": {
                    "status": {"code": "0"},
                    "portfel": {"waluta": "PLN"},
                    "tickers": {
                        "0": {
                            "tickerClear": "PKO",
                            "data": "2026-12-30",
                            "liczbaJednostek": "10",
                            "cenaZakupu": "55.5",
                            "walutaWaloru": "PLN",
                            "nazwa": "PKO Bank Polski",
                        },
                        "1": {
                            "tickerClear": "EDO_0436",
                            "data": "2026-12-30",
                            "liczbaJednostek": "+2",
                            "cenaZakupu": "100&nbsp;000,00",
                            "walutaWaloru": "PLN",
                        },
                    },
                },
                "W2": {"portfel": {"waluta": "PLN"}, "tickers": {}},
            }
        )

        first = myfund.sync_myfund(conn, client=fake, now=now)
        conn.commit()

        assert first.status == "ok"
        assert first.counts["totals"] == {"portfolios": 2, "holdings": 2, "failed": 0}
        assert first.counts["wallets"]["W1"] == {"holdings": 2, "as_of": "2026-12-30"}
        assert first.counts["wallets"]["W2"] == {"holdings": 0, "as_of": "2026-12-30"}

        portfolios = conn.execute(
            "SELECT source, external_id, name, base_currency, last_synced_at "
            "FROM portfolios ORDER BY name"
        ).fetchall()
        assert [
            (r["source"], r["external_id"], r["name"], r["base_currency"], r["last_synced_at"])
            for r in portfolios
        ] == [
            ("myfund", "W1", "W1", "PLN", "2026-12-30T12:00:00+00:00"),
            ("myfund", "W2", "W2", "PLN", "2026-12-30T12:00:00+00:00"),
        ]

        holdings = conn.execute(
            "SELECT ticker, units, avg_cost, currency, as_of FROM holdings ORDER BY ticker"
        ).fetchall()
        assert [
            (r["ticker"], r["units"], r["avg_cost"], r["currency"], r["as_of"])
            for r in holdings
        ] == [
            ("EDO_0436", "2", "100000.00", "PLN", "2026-12-30"),
            ("PKO", "10", "55.5", "PLN", "2026-12-30"),
        ]
        raw = conn.execute(
            "SELECT raw_json FROM holdings WHERE ticker = 'PKO'"
        ).fetchone()["raw_json"]
        assert '"tickerClear":"PKO"' in raw

        # Re-running same day must not duplicate holdings rows.
        second = myfund.sync_myfund(conn, client=fake, now=now + timedelta(minutes=5))
        conn.commit()
        assert second.status == "ok"
        assert conn.execute("SELECT COUNT(*) FROM holdings").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM portfolios").fetchone()[0] == 2
    finally:
        conn.close()


def test_sync_myfund_partial_wallet_failure_is_isolated(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
        fake = _FakeClient(
            {
                "W1": {
                    "portfel": {"waluta": "PLN"},
                    "tickers": {"0": {"tickerClear": "PKO", "data": "2026-12-30", "liczbaJednostek": "1"}},
                },
                "W2": {"portfel": {"waluta": "PLN"}, "tickers": {}},
            },
            fail_on="W2",
        )
        outcome = myfund.sync_myfund(conn, client=fake, now=now)
        conn.commit()
        assert outcome.status == "partial"
        assert outcome.counts["totals"] == {"portfolios": 1, "holdings": 1, "failed": 1}
        assert outcome.counts["wallets"]["W2"]["error"].startswith("MyFundError: mock wallet failure")
        assert conn.execute("SELECT COUNT(*) FROM holdings").fetchone()[0] == 1
    finally:
        conn.close()


def test_sync_myfund_all_wallets_failing_raises(tmp_path):
    conn = _conn(tmp_path)
    try:
        class AllFail(_FakeClient):
            def get_portfolio(self, name: str, *, scope: str | None = None) -> dict:
                raise myfund.MyFundError("boom")

        with pytest.raises(myfund.MyFundError, match="all 2 myfund wallets failed"):
            myfund.sync_myfund(conn, client=AllFail({"W1": {}, "W2": {}}))
    finally:
        conn.close()


def test_myfund_sync_job_registered():
    jobs = default_jobs()
    assert set(jobs) == {"gpw_xls_daily", "rss_fetch", "myfund_sync"}
    spec = jobs["myfund_sync"]
    assert spec.func is myfund.collect_myfund_job
    trigger = build_trigger(spec)
    assert trigger.jitter == 300
    fields = {field.name: str(field) for field in trigger.fields}
    assert fields["hour"] == "18"
    assert fields["minute"] == "30"
