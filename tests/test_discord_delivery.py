"""Discord delivery guards (Phase 3.9, #36): webhook fallback chunking,
bot REST routing + 429 retry, failure alerts on the same channel, delivery
state persistence, no-config behavior, job registration."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from app.config.settings import Settings
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.discord import delivery
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "delivery.db")
    apply_migrations(conn)
    return conn


def _settings(monkeypatch, **overrides) -> Settings:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_ADMIN_PASSWORD", "x")
    monkeypatch.setenv("SECRET_MASTER_KEY", "test-master-key-0123456789abcdef")
    for key in (
        "DISCORD_DAILY_BRIEFING_WEBHOOK",
        "DISCORD_BOT_TOKEN",
        "DISCORD_CHANNEL_ROUTES",
        "DISCORD_PUBLIC_KEY",
        "DISCORD_OWNER_ROLE_ID",
        "DISCORD_GUILD_ID",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in overrides.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


def _briefing(
    conn,
    *,
    date_str: str,
    channel: str,
    status: str = "composed",
    text: str = "Briefing text",
    reason: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO briefings (date, channel, payload_json, status, reason_if_empty)
        VALUES (?, ?, ?, ?, ?)
        """,
        (date_str, channel, json.dumps({"text": text, "channel": channel}), status, reason),
    )
    conn.commit()


def test_webhook_fallback_chunks_and_marks_sent(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 19, 10, tzinfo=UTC)
        day = date(2026, 12, 31)
        _briefing(conn, date_str="2026-12-31", channel="daily", text="A" * 4500)
        _briefing(conn, date_str="2026-12-31", channel="stocks", text="Stocks section")
        _briefing(
            conn,
            date_str="2026-12-31",
            channel="bonds",
            status="empty",
            text="Bonds missing reason",
            reason="Bonds unavailable",
        )
        settings = _settings(
            monkeypatch,
            DISCORD_DAILY_BRIEFING_WEBHOOK="https://discord.test/api/webhooks/1/token",
        )
        requests: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            requests.append(
                {
                    "url": str(request.url),
                    "content": body["content"],
                    "auth": request.headers.get("authorization"),
                }
            )
            return httpx.Response(204)

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = delivery.deliver_briefings(
            conn, settings=settings, client=client, now=now, day=day
        )

        assert outcome.status == "ok"
        assert outcome.counts["mode"] == "webhook"
        assert outcome.counts["pending"] == 3
        assert outcome.counts["sent"] == 3
        assert outcome.counts["failed"] == 0
        assert outcome.counts["chunks"] >= 3
        assert all(len(req["content"]) <= 1900 for req in requests)
        assert all(req["url"] == "https://discord.test/api/webhooks/1/token" for req in requests)
        combined = "".join(req["content"] for req in requests)
        assert "A" * 4500 in combined
        assert "Stocks section" in combined
        assert "Bonds missing reason" in combined

        rows = conn.execute("SELECT * FROM briefings ORDER BY channel").fetchall()
        assert all(row["status"] == "sent" for row in rows)
        assert all(row["delivered_at"] == now.isoformat(timespec="seconds") for row in rows)
        assert all(row["delivery_attempts"] == outcome.counts["chunks"] for row in rows)
        assert all(row["delivery_error"] is None for row in rows)
        assert requests[0]["auth"] is None  # webhook URL auth, no bearer token

        # Already sent -> no pending work and no new HTTP calls.
        second = delivery.deliver_briefings(
            conn, settings=settings, client=client, now=now, day=day
        )
        assert second.counts["pending"] == 0
        assert len(requests) == outcome.counts["chunks"]
    finally:
        conn.close()


def test_bot_routing_429_retry_and_delivery_state(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 19, 10, tzinfo=UTC)
        _briefing(conn, date_str="2026-12-31", channel="stocks", text="Stock briefing")
        settings = _settings(
            monkeypatch,
            DISCORD_BOT_TOKEN="SECRET-BOT-TOKEN",
            DISCORD_CHANNEL_ROUTES='{"stocks":"555"}',
        )
        attempts: list[dict] = []
        sleeps: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            attempts.append(
                {
                    "url": str(request.url),
                    "auth": request.headers.get("authorization"),
                    "content": json.loads(request.content)["content"],
                }
            )
            if len(attempts) == 1:
                return httpx.Response(429, json={"retry_after": 0.05}, headers={"retry-after": "0.05"})
            return httpx.Response(200, json={"id": "1"})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = delivery.deliver_briefings(
            conn,
            settings=settings,
            client=client,
            now=now,
            day=date(2026, 12, 31),
            sleep=sleeps.append,
        )

        assert outcome.status == "ok"
        assert outcome.counts["mode"] == "bot"
        assert outcome.counts["sent"] == 1
        assert outcome.counts["failed"] == 0
        assert outcome.counts["attempts"] == 2
        assert sleeps == [0.05]
        assert attempts[0]["url"] == "https://discord.com/api/v10/channels/555/messages"
        assert attempts[0]["auth"] == "Bot SECRET-BOT-TOKEN"
        assert attempts[1]["content"] == "Stock briefing"
        row = conn.execute("SELECT * FROM briefings").fetchone()
        assert row["status"] == "sent"
        assert row["delivery_attempts"] == 2
        assert row["delivered_at"] == now.isoformat(timespec="seconds")
        assert "SECRET-BOT-TOKEN" not in json.dumps(dict(row))
    finally:
        conn.close()


def test_failed_bot_delivery_alerts_same_channel_and_marks_failed(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 19, 10, tzinfo=UTC)
        _briefing(conn, date_str="2026-12-31", channel="daily", text="Daily briefing")
        settings = _settings(
            monkeypatch,
            DISCORD_BOT_TOKEN="SECRET-BOT-TOKEN",
            DISCORD_CHANNEL_ROUTES='{"daily":"777"}',
        )
        calls: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            calls.append({"url": str(request.url), "content": body["content"]})
            if len(calls) <= 2:  # initial attempt + 1 retry fail
                return httpx.Response(500, text="server error")
            return httpx.Response(200, json={"id": "alert"})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = delivery.deliver_briefings(
            conn,
            settings=settings,
            client=client,
            now=now,
            day=date(2026, 12, 31),
            max_retries=1,
            sleep=lambda _: None,
        )

        assert outcome.status == "partial"
        assert outcome.counts["failed"] == 1
        assert outcome.counts["sent"] == 0
        assert outcome.counts["alerts_sent"] == 1
        assert len(calls) == 3
        assert "Briefing delivery issue" in calls[2]["content"]
        assert calls[2]["url"] == "https://discord.com/api/v10/channels/777/messages"
        row = conn.execute("SELECT * FROM briefings").fetchone()
        assert row["status"] == "failed"
        assert "HTTP 500" in row["delivery_error"]
        assert row["delivered_at"] is None
        assert row["delivery_attempts"] >= 2
        assert "SECRET-BOT-TOKEN" not in json.dumps(dict(row))
    finally:
        conn.close()


def test_delivery_no_pending_skips_config_and_missing_config_raises(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 19, 10, tzinfo=UTC)
        settings = _settings(monkeypatch)  # no Discord config
        empty = delivery.deliver_briefings(
            conn, settings=settings, now=now, day=date(2026, 12, 31)
        )
        assert empty.status == "ok"
        assert empty.counts["pending"] == 0
        assert empty.counts["mode"] is None

        _briefing(conn, date_str="2026-12-31", channel="daily", text="Text")
        with pytest.raises(delivery.DiscordNotConfiguredError):
            delivery.deliver_briefings(
                conn, settings=settings, now=now, day=date(2026, 12, 31)
            )
        # Invalid routes JSON is a configuration error, not a crash without message.
        bad = _settings(
            monkeypatch,
            DISCORD_BOT_TOKEN="tok",
            DISCORD_CHANNEL_ROUTES="not-json",
        )
        with pytest.raises(delivery.DiscordDeliveryError):
            delivery.deliver_briefings(
                conn, settings=bad, now=now, day=date(2026, 12, 31)
            )
    finally:
        conn.close()


def test_briefing_delivery_job_registered():
    jobs = default_jobs()
    spec = jobs["briefing_delivery"]
    assert spec.func is delivery.deliver_briefings_job
    trigger = build_trigger(spec)
    assert trigger.jitter == 120
    fields = {field.name: str(field) for field in trigger.fields}
    assert fields["hour"] == "19"
    assert fields["minute"] == "10"
    assert str(trigger.timezone) == "Europe/Warsaw"
