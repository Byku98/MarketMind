"""Discord subscriber provisioning + routing (Phase 6.1/6.3, #58/#60).

The bot creates one private category and the fixed channel set per subscriber
via Discord REST, with permission overwrites hiding it from @everyone and
granting access only to that subscriber and the bot. Channel layout is fixed:
users cannot create/delete/rename or change routing. Routes are stored in
SQLite per subscriber (DISCORD_CHANNEL_ROUTES remains an optional legacy map).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

import httpx

DISCORD_API_BASE = "https://discord.com/api/v10"
CHANNEL_KEYS = (
    "assistant",
    "purchased",
    "stocks",
    "etfs",
    "bonds",
    "crypto",
    "investors",
    "daily",
)
CHANNEL_TOPICS = {
    "crypto": "Under construction placeholder.",
    "daily": "MarketMind daily briefing.",
    "purchased": "MarketMind purchased portfolio and P/L.",
    "stocks": "MarketMind watchlist stocks.",
    "etfs": "MarketMind watchlist ETFs.",
    "bonds": "MarketMind treasury bond screening note.",
    "investors": "MarketMind public portfolio tracking.",
    "assistant": "MarketMind assistant notes from slash-command configuration.",
}
VIEW_CHANNEL = 1 << 10
SEND_MESSAGES = 1 << 11
MANAGE_CHANNELS = 1 << 4
EMBED_LINKS = 1 << 14
ATTACH_FILES = 1 << 15
READ_MESSAGE_HISTORY = 1 << 16
MANAGE_ROLES = 1 << 28


class ProvisioningError(Exception):
    """Provisioning failed (never contains bot tokens)."""


class OwnerConflictError(ProvisioningError):
    """Another subscriber already holds the single owner role."""


class DiscordAPIError(ProvisioningError):
    """Discord REST call failed (status/path only, no secrets)."""


def _now_iso(now: datetime | None) -> str:
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return now.astimezone(UTC).isoformat(timespec="seconds")


def ensure_subscriber(
    conn: sqlite3.Connection,
    *,
    discord_user_id: str,
    display_name: str | None = None,
    role: str = "subscriber",
    language: str | None = None,
    now: datetime | None = None,
) -> sqlite3.Row:
    """Create/update subscriber; enforces single owner and invite-only guild."""
    discord_user_id = str(discord_user_id).strip()
    if not discord_user_id:
        raise ProvisioningError("discord_user_id is required")
    role = role if role in {"owner", "subscriber"} else "subscriber"
    now_iso = _now_iso(now)
    existing = conn.execute(
        "SELECT * FROM subscribers WHERE discord_user_id = ?", (discord_user_id,)
    ).fetchone()
    if existing is not None:
        new_role = existing["role"]
        if role == "owner" and existing["role"] != "owner":
            owner = conn.execute(
                "SELECT * FROM subscribers WHERE role = 'owner'"
            ).fetchone()
            if owner is not None and owner["discord_user_id"] != discord_user_id:
                raise OwnerConflictError("owner role is already assigned")
            new_role = "owner"
        language_value = language if language in {"pl", "en"} else existing["language"]
        conn.execute(
            "UPDATE subscribers SET display_name = COALESCE(?, display_name), "
            "role = ?, language = ?, updated_at = ? WHERE id = ?",
            (display_name, new_role, language_value, now_iso, existing["id"]),
        )
        conn.execute(
            "INSERT OR IGNORE INTO subscriber_profiles "
            "(subscriber_id, preferences_json, updated_at) VALUES (?, '{}', ?)",
            (existing["id"], now_iso),
        )
        conn.commit()
        return conn.execute(
            "SELECT * FROM subscribers WHERE id = ?", (existing["id"],)
        ).fetchone()
    if role == "owner":
        owner = conn.execute(
            "SELECT * FROM subscribers WHERE role = 'owner'"
        ).fetchone()
        if owner is not None:
            raise OwnerConflictError("owner role is already assigned")
    language_value = language if language in {"pl", "en"} else "pl"
    cur = conn.execute(
        "INSERT INTO subscribers "
        "(discord_user_id, display_name, role, language, active, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, 1, ?, ?)",
        (discord_user_id, display_name, role, language_value, now_iso, now_iso),
    )
    subscriber_id = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO subscriber_profiles (subscriber_id, preferences_json, updated_at) "
        "VALUES (?, '{}', ?)",
        (subscriber_id, now_iso),
    )
    conn.commit()
    return conn.execute(
        "SELECT * FROM subscribers WHERE id = ?", (subscriber_id,)
    ).fetchone()


def record_audit(
    conn: sqlite3.Connection,
    *,
    subscriber_id: int | None,
    action: str,
    payload: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> None:
    conn.execute(
        "INSERT INTO audit_log (subscriber_id, action, payload_json, created_at) "
        "VALUES (?, ?, ?, ?)",
        (
            subscriber_id,
            action,
            json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
            _now_iso(now),
        ),
    )
    conn.commit()


def load_routes(conn: sqlite3.Connection, subscriber_id: int) -> dict[str, str]:
    rows = conn.execute(
        "SELECT channel_key, discord_channel_id FROM subscriber_channel_routes "
        "WHERE subscriber_id = ?",
        (subscriber_id,),
    ).fetchall()
    return {str(r["channel_key"]): str(r["discord_channel_id"]) for r in rows}


def resolve_owner_routes(conn: sqlite3.Connection) -> dict[str, str]:
    owner = conn.execute(
        "SELECT id FROM subscribers WHERE role = 'owner' AND active = 1 LIMIT 1"
    ).fetchone()
    if owner is None:
        return {}
    return load_routes(conn, int(owner["id"]))


def get_subscriber_language(
    conn: sqlite3.Connection, subscriber_id: int | None = None, default: str = "pl"
) -> str:
    if subscriber_id is None:
        row = conn.execute(
            "SELECT language FROM subscribers WHERE role = 'owner' AND active = 1 LIMIT 1"
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT language FROM subscribers WHERE id = ?", (subscriber_id,)
        ).fetchone()
    if row is not None and row["language"] in {"pl", "en"}:
        return str(row["language"])
    return default


def _discord_request(
    client: httpx.Client,
    *,
    token: str,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    url = DISCORD_API_BASE + path
    try:
        response = client.request(
            method,
            url,
            headers={
                "Authorization": f"Bot {token}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
    except httpx.HTTPError as exc:
        raise DiscordAPIError(
            f"Discord transport error on {method} {path}: {type(exc).__name__}"
        ) from None
    if response.status_code not in (200, 201):
        raise DiscordAPIError(
            f"Discord API HTTP {response.status_code} on {method} {path}"
        )
    try:
        data = response.json()
    except ValueError:
        raise DiscordAPIError(
            f"Discord API non-JSON response on {method} {path}"
        ) from None
    if not isinstance(data, dict):
        raise DiscordAPIError(f"Discord API unexpected response on {method} {path}")
    return data


def _permission_overwrites(
    *, guild_id: str, subscriber_discord_id: str, bot_user_id: str
) -> list[dict[str, Any]]:
    subscriber_allow = VIEW_CHANNEL | READ_MESSAGE_HISTORY
    subscriber_deny = MANAGE_CHANNELS | MANAGE_ROLES | SEND_MESSAGES
    bot_allow = (
        VIEW_CHANNEL
        | SEND_MESSAGES
        | EMBED_LINKS
        | ATTACH_FILES
        | READ_MESSAGE_HISTORY
        | MANAGE_CHANNELS
    )
    return [
        {
            "id": str(guild_id),
            "type": 0,  # role (@everyone)
            "allow": "0",
            "deny": str(VIEW_CHANNEL),
        },
        {
            "id": str(subscriber_discord_id),
            "type": 1,  # member
            "allow": str(subscriber_allow),
            "deny": str(subscriber_deny),
        },
        {
            "id": str(bot_user_id),
            "type": 1,
            "allow": str(bot_allow),
            "deny": "0",
        },
    ]


def provision_subscriber_channels(
    conn: sqlite3.Connection,
    *,
    subscriber_id: int,
    guild_id: str,
    token: str,
    client: httpx.Client,
    now: datetime | None = None,
) -> dict[str, str]:
    """Create the fixed private channel set for one subscriber (idempotent)."""
    if not str(guild_id or "").strip() or not str(token or "").strip():
        raise ProvisioningError("guild_id and bot token are required for provisioning")
    subscriber = conn.execute(
        "SELECT * FROM subscribers WHERE id = ?", (subscriber_id,)
    ).fetchone()
    if subscriber is None:
        raise ProvisioningError("subscriber not found")
    existing_routes = load_routes(conn, subscriber_id)
    if all(key in existing_routes for key in CHANNEL_KEYS):
        return existing_routes

    me = _discord_request(client, token=token, method="GET", path="/users/@me")
    bot_user_id = str(me.get("id") or "").strip()
    if not bot_user_id:
        raise DiscordAPIError("Discord /users/@me missing id")

    overwrites = _permission_overwrites(
        guild_id=str(guild_id),
        subscriber_discord_id=str(subscriber["discord_user_id"]),
        bot_user_id=bot_user_id,
    )
    category_row = conn.execute(
        "SELECT category_id FROM subscriber_channel_routes "
        "WHERE subscriber_id = ? AND category_id IS NOT NULL LIMIT 1",
        (subscriber_id,),
    ).fetchone()
    category_id = str(category_row["category_id"]) if category_row else None
    if category_id is None:
        category = _discord_request(
            client,
            token=token,
            method="POST",
            path=f"/guilds/{guild_id}/channels",
            payload={
                "name": f"marketmind-{subscriber_id}",
                "type": 4,
                "permission_overwrites": overwrites,
            },
        )
        category_id = str(category.get("id") or "")
        if not category_id:
            raise DiscordAPIError("Discord category create missing id")
    now_iso = _now_iso(now)
    for channel_key in CHANNEL_KEYS:
        if channel_key in existing_routes:
            continue
        payload: dict[str, Any] = {
            "name": channel_key,
            "type": 0,
            "parent_id": category_id,
            "permission_overwrites": overwrites,
            "topic": CHANNEL_TOPICS[channel_key],
        }
        created = _discord_request(
            client,
            token=token,
            method="POST",
            path=f"/guilds/{guild_id}/channels",
            payload=payload,
        )
        channel_id = str(created.get("id") or "")
        if not channel_id:
            raise DiscordAPIError(
                f"Discord channel create missing id for {channel_key}"
            )
        conn.execute(
            "INSERT INTO subscriber_channel_routes "
            "(subscriber_id, channel_key, discord_channel_id, category_id, "
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (subscriber_id, channel_key) DO UPDATE SET "
            "discord_channel_id = excluded.discord_channel_id, "
            "category_id = excluded.category_id, updated_at = excluded.updated_at",
            (subscriber_id, channel_key, channel_id, category_id, now_iso, now_iso),
        )
        conn.commit()
        existing_routes[channel_key] = channel_id
    return existing_routes
