"""NBP FX collector guards (Phase 2.4, #14): exact decimal preservation,
404 holiday handling, idempotent fx_rates upsert, job registration."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import pytest

from app.collectors import nbp
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "nbp.db")
    apply_migrations(conn)
    return conn


SAMPLE = (
    b'[{"table":"A","no":"252/A/NBP/2026","effectiveDate":"2026-12-30",'
    b'"rates":[{"currency":"dolar ameryka\\u0144ski","code":"USD","mid":4.1821},'
    b'{"currency":"euro","code":"EUR","mid":4.4368},'
    b'{"currency":"peso filipi\\u0144skie","code":"PHP","mid":0.0650}]}]'
)


def test_parse_nbp_preserves_exact_mid_strings():
    table = nbp.parse_nbp_table(SAMPLE)
    assert table.table == "A"
    assert table.number == "252/A/NBP/2026"
    assert table.effective_date == "2026-12-30"
    assert [(r.code, r.mid) for r in table.rates] == [
        ("USD", "4.1821"),
        ("EUR", "4.4368"),
        ("PHP", "0.0650"),  # trailing zero preserved (no float round-trip)
    ]


def test_parse_nbp_rejects_bad_payloads():
    for payload in (
        b"not json",
        b"{}",
        b"[]",
        b'[{"table":"B","effectiveDate":"2026-12-30","rates":[]}]',
        b'[{"table":"A","effectiveDate":"30-12-2026","rates":[]}]',
        b'[{"table":"A","effectiveDate":"2026-12-30","rates":[]}]',
        b'[{"table":"A","effectiveDate":"2026-12-30","rates":[{"code":"USD","mid":"abc"}]}]',
        b'[{"table":"A","effectiveDate":"2026-12-30","rates":[{"code":"USD","mid":"4.1821"}]}]',
        b'[{"table":"A","effectiveDate":"2026-12-30","rates":[{"code":"USD","mid":0}]}]',
        b'[{"table":"A","effectiveDate":"2026-12-30","rates":[{"code":"USD","mid":1},{"code":"USD","mid":2}]}]',
        SAMPLE + b'[{"table":"A","effectiveDate":"2026-12-30","rates":[{"code":"USD","mid":1}]}]',
    ):
        with pytest.raises(nbp.NbpError):
            nbp.parse_nbp_table(payload)


def test_fetch_nbp_urls_and_404_holiday_is_none():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "/2026-12-25/" in request.url.path:
            return httpx.Response(404, text="404 NotFound - Brak danych")
        if "/2026-12-30/" in request.url.path:
            return httpx.Response(200, content=SAMPLE, headers={"content-type": "application/json"})
        return httpx.Response(200, content=SAMPLE, headers={"content-type": "application/json"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        latest = nbp.fetch_nbp_table_a(client=client)
        dated = nbp.fetch_nbp_table_a(day=date(2026, 12, 30), client=client)
        holiday = nbp.fetch_nbp_table_a(day=date(2026, 12, 25), client=client)
    finally:
        client.close()

    assert latest is not None and dated is not None and dated.effective_date == "2026-12-30"
    assert holiday is None
    assert str(seen[0].url) == "https://api.nbp.pl/api/exchangerates/tables/A/?format=json"
    assert str(seen[1].url) == (
        "https://api.nbp.pl/api/exchangerates/tables/A/2026-12-30/?format=json"
    )
    assert "Chrome" not in seen[0].headers["user-agent"]  # honest UA, no bot spoofing


def test_fetch_nbp_errors_on_http_and_non_json():
    err_client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(400, text="bad range"))
    )
    try:
        with pytest.raises(nbp.NbpError, match="HTTP 400"):
            nbp.fetch_nbp_table_a(client=err_client)
    finally:
        err_client.close()

    html_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, text="<html>x</html>", headers={"content-type": "text/html"}
            )
        )
    )
    try:
        with pytest.raises(nbp.NbpError, match="non-JSON"):
            nbp.fetch_nbp_table_a(client=html_client)
    finally:
        html_client.close()

    latest_404 = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(404, text="not found"))
    )
    try:
        with pytest.raises(nbp.NbpError, match="HTTP 404"):
            nbp.fetch_nbp_table_a(client=latest_404)
    finally:
        latest_404.close()

    def network_boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection reset")

    net_client = httpx.Client(transport=httpx.MockTransport(network_boom))
    try:
        with pytest.raises(nbp.NbpError, match="NBP request failed: ConnectError"):
            nbp.fetch_nbp_table_a(client=net_client)
    finally:
        net_client.close()


def test_collect_nbp_upserts_table_idempotently(tmp_path):
    conn = _conn(tmp_path)
    try:
        calls: list[date | None] = []

        def fetcher(day=None, client=None):
            calls.append(day)
            return nbp.parse_nbp_table(SAMPLE)

        first = nbp.collect_nbp_fx(conn, fetcher=fetcher)
        conn.commit()
        second = nbp.collect_nbp_fx(conn, fetcher=fetcher)
        conn.commit()

        assert first.status == "ok"
        assert first.counts == {
            "effective_date": "2026-12-30",
            "table": "A",
            "number": "252/A/NBP/2026",
            "rates": 3,
            "new": True,
        }
        assert second.counts["new"] is False
        assert calls == [None, None]

        rows = conn.execute(
            "SELECT date, base, quote, rate, source FROM fx_rates ORDER BY base"
        ).fetchall()
        assert [(r["date"], r["base"], r["quote"], r["rate"], r["source"]) for r in rows] == [
            ("2026-12-30", "EUR", "PLN", "4.4368", "nbp"),
            ("2026-12-30", "PHP", "PLN", "0.0650", "nbp"),
            ("2026-12-30", "USD", "PLN", "4.1821", "nbp"),
        ]
        assert conn.execute("SELECT COUNT(*) FROM fx_rates").fetchone()[0] == 3
    finally:
        conn.close()


def test_collect_nbp_no_data_for_holiday_is_partial_without_error(tmp_path):
    conn = _conn(tmp_path)
    try:
        outcome = nbp.collect_nbp_fx(
            conn, day=date(2026, 12, 25), fetcher=lambda day=None, client=None: None
        )
        assert outcome.status == "partial"
        assert outcome.counts == {
            "day": "2026-12-25",
            "no_data": True,
            "effective_date": None,
            "rates": 0,
        }
        assert conn.execute("SELECT COUNT(*) FROM fx_rates").fetchone()[0] == 0
    finally:
        conn.close()


def test_collect_nbp_daily_job_catches_up_late_publication(tmp_path):
    conn = _conn(tmp_path)
    try:
        def sample(day: date) -> bytes:
            return (
                f'[{{"table":"A","no":"N","effectiveDate":"{day.isoformat()}",'
                f'"rates":[{{"code":"USD","mid":4.0}}]}}]'
            ).encode()

        available = {"2026-12-29", "2026-12-30"}
        calls: list[str | None] = []

        def fetcher(day=None, client=None):
            calls.append(day.isoformat() if day else None)
            if day is None or day.isoformat() not in available:
                return None
            return nbp.parse_nbp_table(sample(day))

        first = nbp.collect_nbp_daily_job(
            conn, today=date(2026, 12, 31), fetcher=fetcher
        )
        conn.commit()

        assert first.status == "ok"
        assert first.counts["totals"] == {"stored_dates": 2, "no_data": 3, "errors": 0}
        assert [r["date"] for r in conn.execute("SELECT date FROM fx_rates ORDER BY date")] == [
            "2026-12-29",
            "2026-12-30",
        ]

        # Today's table was late; next run catches it via the dated endpoint.
        available.add("2026-12-31")
        second = nbp.collect_nbp_daily_job(
            conn, today=date(2027, 1, 4), fetcher=fetcher
        )
        conn.commit()
        assert second.counts["dates"]["2026-12-31"]["effective_date"] == "2026-12-31"
        assert second.counts["dates"]["2026-12-30"] == {"skipped_existing": True}
        dates = [r["date"] for r in conn.execute("SELECT date FROM fx_rates ORDER BY date")]
        assert dates == ["2026-12-29", "2026-12-30", "2026-12-31"]
        assert "2026-12-31" in calls
    finally:
        conn.close()


def test_nbp_fx_job_registered():
    jobs = default_jobs()
    spec = jobs["nbp_fx_daily"]
    assert spec.func is nbp.collect_nbp_job
    trigger = build_trigger(spec)
    assert trigger.jitter == 600
    fields = {field.name: str(field) for field in trigger.fields}
    assert fields["hour"] == "13"
    assert fields["minute"] == "0"
    assert fields["day_of_week"] == "mon-fri"
    assert str(trigger.timezone) == "Europe/Warsaw"
