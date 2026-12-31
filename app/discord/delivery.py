"""Discord briefing delivery (Phase 3.9, #36).

Bot REST delivery to fixed channel routes (`DISCORD_BOT_TOKEN` +
`DISCORD_CHANNEL_ROUTES` JSON map); owner/legacy single-channel webhook
fallback (`DISCORD_DAILY_BRIEFING_WEBHOOK`) only when no bot routing is
configured. Handles 1900 UTF-16-unit message chunking, 429 retry_after,
5xx/network exponential backoff retries, same-channel failure alerts (with
owner-webhook fallback; revisit for Phase 6 multi-tenant isolation), and
sweeps earlier pending/failed rows (failed rows are retryable while
`delivery_attempts < max_delivery_attempts`). Secrets never appear in errors
or stored rows. A mid-chunk failure may leave an earlier chunk posted; the
alert wording says the briefing "(may be incomplete or missing)" and failed
rows can be retried.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.briefing.composer import CHANNELS
from app.config.settings import Settings, load_settings
from app.scheduler.runner import JobOutcome, redact_error_text

DISCORD_API_BASE = "https://discord.com/api/v10"
WARSAW = ZoneInfo("Europe/Warsaw")
MAX_MESSAGE_CHARS = 1900  # UTF-16 units, safety margin under Discord's 2000
DEFAULT_MAX_DELIVERY_ATTEMPTS = 5
ALERT_PREFIX = "⚠️ **Briefing delivery issue**"
ALERT_SUFFIX = (
    "The briefing may be incomplete or missing from this channel. "
    "Please check MarketMind logs."
)


class DiscordDeliveryError(Exception):
    """Base delivery error (never contains tokens); exposes attempt count."""

    def __init__(self, message: str, *, attempts: int = 0) -> None:
        super().__init__(message)
        self.attempts = attempts


class DiscordNotConfiguredError(DiscordDeliveryError):
    """No bot routing or webhook configured for pending briefings."""


def _utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _chunks(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    if _utf16_units(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    current_units = 0
    for char in text:
        units = _utf16_units(char)
        if current and current_units + units > limit:
            chunks.append(current)
            current = ""
            current_units = 0
        current += char
        current_units += units
    if current:
        chunks.append(current)
    return chunks or [text[:limit]]


def _parse_routes(settings: Settings, routes: dict[str, str] | None) -> dict[str, str]:
    if routes is not None:
        return {str(k).lstrip("#"): str(v).strip() for k, v in routes.items() if str(v).strip()}
    raw = (settings.discord_channel_routes or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise DiscordDeliveryError(f"DISCORD_CHANNEL_ROUTES is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise DiscordDeliveryError("DISCORD_CHANNEL_ROUTES must be a JSON object")
    return {
        str(k).lstrip("#"): str(v).strip()
        for k, v in data.items()
        if str(v).strip()
    }


def _post_with_retry(
    *,
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    content: str,
    max_retries: int,
    sleep: Callable[[float], None],
    base_backoff: float,
) -> int:
    """POST one Discord message; return attempts; raise with exact attempts."""
    attempts = 0
    last_error = "delivery failed"
    for attempt in range(1, max_retries + 2):
        attempts = attempt
        try:
            response = client.post(url, headers=headers, json={"content": content})
        except httpx.HTTPError as exc:
            last_error = f"transport error: {type(exc).__name__}"
            if attempt <= max_retries:
                sleep(base_backoff * (2 ** (attempt - 1)))
                continue
            break
        if response.status_code in (200, 201, 204):
            return attempts
        if response.status_code == 429:
            retry_after = 0.0
            header_value = response.headers.get("retry-after")
            if header_value:
                try:
                    retry_after = float(header_value)
                except ValueError:
                    retry_after = 0.0
            if not retry_after:
                try:
                    body = response.json()
                    retry_after = float(body.get("retry_after", 0.0) or 0.0)
                except Exception:
                    retry_after = 0.0
            delay = max(retry_after, 0.0)
            last_error = f"rate limited (retry_after={delay}s)"
            if attempt <= max_retries:
                sleep(delay)
                continue
            break
        if response.status_code >= 500:
            last_error = f"HTTP {response.status_code}"
            if attempt <= max_retries:
                sleep(base_backoff * (2 ** (attempt - 1)))
                continue
            break
        last_error = f"HTTP {response.status_code}"
        break
    raise DiscordDeliveryError(
        f"{last_error}; attempts={attempts}"[:500], attempts=attempts
    )


def _send_message(
    *,
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    text: str,
    max_retries: int,
    sleep: Callable[[float], None],
    base_backoff: float,
) -> tuple[int, int]:
    """Send text in chunks; returns (chunks_sent, total_attempts)."""
    total_attempts = 0
    chunks = _chunks(text)
    for chunk in chunks:
        try:
            attempts = _post_with_retry(
                client=client,
                url=url,
                headers=headers,
                content=chunk,
                max_retries=max_retries,
                sleep=sleep,
                base_backoff=base_backoff,
            )
        except DiscordDeliveryError as exc:
            raise DiscordDeliveryError(
                str(exc), attempts=total_attempts + max(exc.attempts, 1)
            ) from None
        total_attempts += attempts
    return len(chunks), total_attempts


def _alert_target(
    *,
    client: httpx.Client,
    preferred_url: str | None,
    preferred_headers: dict[str, str],
    webhook_url: str | None,
    text: str,
    sleep: Callable[[float], None],
    base_backoff: float,
) -> bool:
    """Alert on same channel first, then optional webhook fallback."""
    if preferred_url:
        try:
            _send_message(
                client=client,
                url=preferred_url,
                headers=preferred_headers,
                text=text,
                max_retries=1,
                sleep=sleep,
                base_backoff=base_backoff,
            )
            return True
        except DiscordDeliveryError:
            pass
    if webhook_url and webhook_url != preferred_url:
        try:
            _send_message(
                client=client,
                url=webhook_url,
                headers={"Content-Type": "application/json"},
                text=text,
                max_retries=1,
                sleep=sleep,
                base_backoff=base_backoff,
            )
            return True
        except DiscordDeliveryError:
            pass
    return False


def _update_briefings(
    conn: sqlite3.Connection,
    rows: list[sqlite3.Row],
    *,
    status: str,
    delivered_at: str | None,
    error: str | None,
    attempts_delta: int,
) -> None:
    if not rows:
        return
    for row in rows:
        conn.execute(
            """
            UPDATE briefings
            SET status = ?, delivered_at = ?, delivery_error = ?,
                delivery_attempts = delivery_attempts + ?
            WHERE id = ?
            """,
            (status, delivered_at, error, attempts_delta, int(row["id"])),
        )
    conn.commit()


def _target_date(now: datetime, day: date | None) -> str:
    return (day or now.astimezone(WARSAW).date()).isoformat()


def deliver_briefings(
    conn: sqlite3.Connection,
    *,
    settings: Settings | None = None,
    client: httpx.Client | None = None,
    now: datetime | None = None,
    day: date | None = None,
    sweep_backlog: bool | None = None,
    channel_routes: dict[str, str] | None = None,
    webhook_url: str | None = None,
    max_retries: int = 3,
    base_backoff_seconds: float = 5.0,
    max_delivery_attempts: int = DEFAULT_MAX_DELIVERY_ATTEMPTS,
    sleep: Callable[[float], None] = time.sleep,
) -> JobOutcome:
    """Deliver pending/failed briefing rows; sweep earlier rows by default."""
    now = now or datetime.now(UTC)
    now_iso = now.isoformat(timespec="seconds")
    target_date = _target_date(now, day)
    effective_sweep = (day is None) if sweep_backlog is None else sweep_backlog
    retryable = (
        "(status IN ('composed', 'empty') OR "
        "(status = 'failed' AND delivery_attempts < ?))"
    )
    if effective_sweep:
        rows = conn.execute(
            f"""
            SELECT id, date, channel, payload_json, status, delivery_attempts
            FROM briefings
            WHERE {retryable} AND date <= ?
            ORDER BY date ASC, id ASC
            """,
            (max_delivery_attempts, target_date),
        ).fetchall()
    else:
        rows = conn.execute(
            f"""
            SELECT id, date, channel, payload_json, status, delivery_attempts
            FROM briefings
            WHERE {retryable} AND date = ?
            ORDER BY id ASC
            """,
            (max_delivery_attempts, target_date),
        ).fetchall()
    counts: dict[str, Any] = {
        "date": target_date,
        "mode": None,
        "pending": len(rows),
        "sent": 0,
        "late_sent": 0,
        "failed": 0,
        "alerts_sent": 0,
        "chunks": 0,
        "attempts": 0,
    }
    if not rows:
        return JobOutcome(counts=counts, status="ok")

    settings = settings or load_settings()
    bot_token = (settings.discord_bot_token or "").strip()
    webhook = (webhook_url or settings.discord_daily_briefing_webhook or "").strip()
    routes = _parse_routes(settings, channel_routes)
    if not routes:
        from app.discord.provisioning import resolve_owner_routes

        routes = resolve_owner_routes(conn)
    use_bot = bool(bot_token and routes)
    if not use_bot and not webhook:
        raise DiscordNotConfiguredError(
            "delivery needs DISCORD_BOT_TOKEN with channel routes or "
            "DISCORD_DAILY_BRIEFING_WEBHOOK"
        )

    own_client = client is None
    http = client or httpx.Client(timeout=30.0)
    try:
        if use_bot:
            counts["mode"] = "bot"
            if webhook:
                counts["webhook_fallback_configured"] = True
            headers = {"Authorization": f"Bot {bot_token}", "Content-Type": "application/json"}
            for row in rows:
                channel = str(row["channel"]).lstrip("#")
                payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
                text = str(payload.get("text") or "").strip() or f"Briefing {row['date']} {channel}"
                route = routes.get(channel)
                if not route:
                    error = f"no channel route for {channel}"
                    _update_briefings(
                        conn, [row], status="failed", delivered_at=None,
                        error=error, attempts_delta=1,
                    )
                    counts["failed"] += 1
                    alert_text = f"{ALERT_PREFIX} — `#{channel}` ({row['date']}).\n{ALERT_SUFFIX}"
                    if _alert_target(
                        client=http,
                        preferred_url=None,
                        preferred_headers=headers,
                        webhook_url=webhook or None,
                        text=alert_text,
                        sleep=sleep,
                        base_backoff=base_backoff_seconds,
                    ):
                        counts["alerts_sent"] += 1
                    continue
                url = f"{DISCORD_API_BASE}/channels/{route}/messages"
                try:
                    n_chunks, attempts = _send_message(
                        client=http,
                        url=url,
                        headers=headers,
                        text=text,
                        max_retries=max_retries,
                        sleep=sleep,
                        base_backoff=base_backoff_seconds,
                    )
                except DiscordDeliveryError as exc:
                    error = redact_error_text(str(exc))[:500]
                    actual_attempts = max(exc.attempts, 1)
                    _update_briefings(
                        conn, [row], status="failed", delivered_at=None,
                        error=error, attempts_delta=actual_attempts,
                    )
                    counts["failed"] += 1
                    counts["attempts"] += actual_attempts
                    alert_text = f"{ALERT_PREFIX} — `#{channel}` ({row['date']}).\n{ALERT_SUFFIX}"
                    if _alert_target(
                        client=http,
                        preferred_url=url,
                        preferred_headers=headers,
                        webhook_url=webhook or None,
                        text=alert_text,
                        sleep=sleep,
                        base_backoff=base_backoff_seconds,
                    ):
                        counts["alerts_sent"] += 1
                    continue
                _update_briefings(
                    conn, [row], status="sent", delivered_at=now_iso,
                    error=None, attempts_delta=attempts,
                )
                counts["sent"] += 1
                counts["chunks"] += n_chunks
                counts["attempts"] += attempts
                if str(row["date"]) != target_date:
                    counts["late_sent"] += 1
        else:
            counts["mode"] = "webhook"
            if bot_token and not routes:
                counts["config_warning"] = (
                    "DISCORD_BOT_TOKEN set without channel routes; using webhook fallback"
                )
            ordered = sorted(
                rows,
                key=lambda r: (
                    str(r["date"]),
                    CHANNELS.index(str(r["channel"]))
                    if str(r["channel"]) in CHANNELS
                    else len(CHANNELS),
                    int(r["id"]),
                ),
            )
            texts: list[str] = []
            for row in ordered:
                payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
                text = str(payload.get("text") or "").strip()
                if text:
                    texts.append(text)
            combined = "\n\n---\n\n".join(texts) if texts else f"Briefing {target_date}"
            _update_ids = ordered
            headers = {"Content-Type": "application/json"}
            try:
                n_chunks, attempts = _send_message(
                    client=http,
                    url=webhook,
                    headers=headers,
                    text=combined,
                    max_retries=max_retries,
                    sleep=sleep,
                    base_backoff=base_backoff_seconds,
                )
            except DiscordDeliveryError as exc:
                error = redact_error_text(str(exc))[:500]
                actual_attempts = max(exc.attempts, 1)
                _update_briefings(
                    conn, list(_update_ids), status="failed", delivered_at=None,
                    error=error, attempts_delta=actual_attempts,
                )
                counts["failed"] = len(rows)
                counts["attempts"] += actual_attempts
                alert_text = f"{ALERT_PREFIX} — {target_date}.\n{ALERT_SUFFIX}"
                if _alert_target(
                    client=http,
                    preferred_url=webhook,
                    preferred_headers=headers,
                    webhook_url=None,
                    text=alert_text,
                    sleep=sleep,
                    base_backoff=base_backoff_seconds,
                ):
                    counts["alerts_sent"] += 1
            else:
                _update_briefings(
                    conn, list(_update_ids), status="sent", delivered_at=now_iso,
                    error=None, attempts_delta=attempts,
                )
                counts["sent"] = len(rows)
                counts["chunks"] = n_chunks
                counts["attempts"] = attempts
                counts["late_sent"] = sum(
                    1 for row in ordered if str(row["date"]) != target_date
                )
    finally:
        if own_client:
            http.close()
    status = "partial" if counts["failed"] else "ok"
    return JobOutcome(counts=counts, status=status)


def deliver_briefings_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: deliver pending briefings for today + backlog sweep."""
    return deliver_briefings(conn)
