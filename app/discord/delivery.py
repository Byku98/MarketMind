"""Discord briefing delivery (Phase 3.9, #36).

Bot REST delivery to fixed channel routes (`DISCORD_BOT_TOKEN` +
`DISCORD_CHANNEL_ROUTES` JSON map); owner/legacy single-channel webhook
fallback (`DISCORD_DAILY_BRIEFING_WEBHOOK`) only when no bot routing is
configured. Handles 2000-char message chunking, 429 retry_after, 5xx/network
backoff retries, and alerts on the same channel (or fallback webhook) when a
briefing cannot be delivered. Delivery status/attempts/error are persisted
in `briefings`; secrets never appear in errors or stored rows.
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
MAX_MESSAGE_CHARS = 1900  # safety margin under Discord's 2000-char limit
ALERT_PREFIX = "⚠️ **Briefing delivery issue**"
ALERT_SUFFIX = "Please check MarketMind logs; the briefing was not delivered to this channel."


class DiscordDeliveryError(Exception):
    """Base delivery error (never contains tokens)."""


class DiscordNotConfiguredError(DiscordDeliveryError):
    """No bot routing or webhook configured for pending briefings."""


def _utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _chunks(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            for i in range(0, len(line), limit):
                chunks.append(line[i : i + limit])
            continue
        if len(current) + len(line) > limit and current:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    return chunks or [text[:limit]]


def _parse_routes(settings: Settings, routes: dict[str, str] | None) -> dict[str, str]:
    if routes is not None:
        return dict(routes)
    raw = (settings.discord_channel_routes or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise DiscordDeliveryError(f"DISCORD_CHANNEL_ROUTES is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise DiscordDeliveryError("DISCORD_CHANNEL_ROUTES must be a JSON object")
    return {str(k).lstrip("#"): str(v) for k, v in data.items() if str(v).strip()}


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
    """POST one Discord message chunk with 429/5xx/network retry; return attempts."""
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
            try:
                retry_after = float(header_value) if header_value else 0.0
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
        f"{last_error}; attempts={attempts}"[:500]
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
        total_attempts += _post_with_retry(
            client=client,
            url=url,
            headers=headers,
            content=chunk,
            max_retries=max_retries,
            sleep=sleep,
            base_backoff=base_backoff,
        )
    return len(chunks), total_attempts


def _update_briefing(
    conn: sqlite3.Connection,
    row_ids: list[int],
    *,
    status: str,
    delivered_at: str | None,
    error: str | None,
    attempts_delta: int,
) -> None:
    if not row_ids:
        return
    placeholders = ",".join("?" for _ in row_ids)
    conn.execute(
        f"""
        UPDATE briefings
        SET status = ?,
            delivered_at = ?,
            delivery_error = ?,
            delivery_attempts = delivery_attempts + ?
        WHERE id IN ({placeholders})
        """,
        [status, delivered_at, error, attempts_delta, *row_ids],
    )
    conn.commit()


def _target_date(
    now: datetime, day: date | None
) -> str:
    if isinstance(day, datetime):  # pragma: no cover - defensive
        return day.astimezone(WARSAW).date().isoformat()
    return (day or now.astimezone(WARSAW).date()).isoformat()


def deliver_briefings(
    conn: sqlite3.Connection,
    *,
    settings: Settings | None = None,
    client: httpx.Client | None = None,
    now: datetime | None = None,
    day: date | None = None,
    channel_routes: dict[str, str] | None = None,
    webhook_url: str | None = None,
    max_retries: int = 3,
    base_backoff_seconds: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> JobOutcome:
    """Deliver pending `composed`/`empty` briefing rows for the target date."""
    now = now or datetime.now(UTC)
    now_iso = now.isoformat(timespec="seconds")
    target_date = _target_date(now, day)
    rows = conn.execute(
        """
        SELECT id, date, channel, payload_json, status
        FROM briefings
        WHERE date = ? AND status IN ('composed', 'empty')
        ORDER BY id
        """,
        (target_date,),
    ).fetchall()
    counts: dict[str, Any] = {
        "date": target_date,
        "mode": None,
        "pending": len(rows),
        "sent": 0,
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
            headers = {"Authorization": f"Bot {bot_token}", "Content-Type": "application/json"}
            for row in rows:
                channel = str(row["channel"]).lstrip("#")
                payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
                text = str(payload.get("text") or "").strip() or f"Briefing {row['date']} {channel}"
                route = routes.get(channel) or routes.get(f"#{channel}")
                if not route:
                    error = f"no channel route for {channel}"
                    _update_briefing(
                        conn, [int(row["id"])], status="failed", delivered_at=None,
                        error=error, attempts_delta=0,
                    )
                    counts["failed"] += 1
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
                    _update_briefing(
                        conn, [int(row["id"])], status="failed", delivered_at=None,
                        error=error, attempts_delta=max_retries + 1,
                    )
                    counts["failed"] += 1
                    # Alert on the same channel; fallback to webhook if set.
                    alert_text = f"{ALERT_PREFIX} — `#{channel}` ({row['date']}).\n{ALERT_SUFFIX}"
                    try:
                        _send_message(
                            client=http,
                            url=url,
                            headers=headers,
                            text=alert_text,
                            max_retries=1,
                            sleep=sleep,
                            base_backoff=base_backoff_seconds,
                        )
                        counts["alerts_sent"] += 1
                    except DiscordDeliveryError:
                        if webhook:
                            try:
                                _send_message(
                                    client=http,
                                    url=webhook,
                                    headers={"Content-Type": "application/json"},
                                    text=alert_text,
                                    max_retries=1,
                                    sleep=sleep,
                                    base_backoff=base_backoff_seconds,
                                )
                                counts["alerts_sent"] += 1
                            except DiscordDeliveryError:
                                pass
                    continue
                _update_briefing(
                    conn, [int(row["id"])], status="sent", delivered_at=now_iso,
                    error=None, attempts_delta=attempts,
                )
                counts["sent"] += 1
                counts["chunks"] += n_chunks
                counts["attempts"] += attempts
        else:
            counts["mode"] = "webhook"
            ordered = sorted(
                rows,
                key=lambda r: CHANNELS.index(str(r["channel"]))
                if str(r["channel"]) in CHANNELS
                else len(CHANNELS),
            )
            texts: list[str] = []
            for row in ordered:
                payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
                text = str(payload.get("text") or "").strip()
                if text:
                    texts.append(text)
            combined = "\n\n---\n\n".join(texts) if texts else f"Briefing {target_date}"
            ids = [int(row["id"]) for row in rows]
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
                _update_briefing(
                    conn, ids, status="failed", delivered_at=None, error=error,
                    attempts_delta=max_retries + 1,
                )
                counts["failed"] = len(rows)
                alert_text = f"{ALERT_PREFIX} — {target_date}.\n{ALERT_SUFFIX}"
                try:
                    _send_message(
                        client=http,
                        url=webhook,
                        headers=headers,
                        text=alert_text,
                        max_retries=1,
                        sleep=sleep,
                        base_backoff=base_backoff_seconds,
                    )
                    counts["alerts_sent"] += 1
                except DiscordDeliveryError:
                    pass
            else:
                _update_briefing(
                    conn, ids, status="sent", delivered_at=now_iso, error=None,
                    attempts_delta=attempts,
                )
                counts["sent"] = len(rows)
                counts["chunks"] = n_chunks
                counts["attempts"] = attempts
    finally:
        if own_client:
            http.close()
    status = "partial" if counts["failed"] else "ok"
    return JobOutcome(counts=counts, status=status)


def deliver_briefings_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: deliver pending briefings for today."""
    return deliver_briefings(conn)
