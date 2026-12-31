"""Discord HTTP interactions endpoint + slash-command surface (Phase 6.2, #59).

Signature-verified FastAPI route (Ed25519 timestamp+raw body), immediate
deferred ack (type 5) and background follow-up edit. No Gateway websocket and
no message-content intent. Commands/config stay English; replies/follow-ups
use the subscriber's stored language for feed-facing text.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse

from app.config.settings import Settings
from app.discord.provisioning import (
    CHANNEL_KEYS,
    ProvisioningError,
    ensure_subscriber,
    get_subscriber_language,
    load_routes,
    provision_subscriber_channels,
    record_audit,
)

DISCORD_API_BASE = "https://discord.com/api/v10"
INTERACTION_PING = 1
INTERACTION_APPLICATION_COMMAND = 2
RESPONSE_PONG = 1
RESPONSE_CHANNEL_MESSAGE = 4
RESPONSE_DEFERRED_CHANNEL_MESSAGE = 5
EPHEMERAL_FLAG = 64

COMMAND_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "track",
        "description": "Add or remove a tracked symbol",
        "options": [
            {
                "name": "action",
                "description": "add or remove",
                "type": 3,
                "required": True,
                "choices": [
                    {"name": "add", "value": "add"},
                    {"name": "remove", "value": "remove"},
                ],
            },
            {"name": "ticker", "description": "Symbol ticker", "type": 3, "required": True},
        ],
    },
    {
        "name": "purchase",
        "description": "Manage your manual purchase ledger",
        "options": [
            {
                "name": "action",
                "description": "add, edit, or remove",
                "type": 3,
                "required": True,
                "choices": [
                    {"name": "add", "value": "add"},
                    {"name": "edit", "value": "edit"},
                    {"name": "remove", "value": "remove"},
                ],
            },
            {"name": "symbol", "description": "Symbol ticker", "type": 3, "required": False},
            {"name": "qty", "description": "Quantity", "type": 3, "required": False},
            {"name": "price", "description": "Unit price", "type": 3, "required": False},
            {"name": "currency", "description": "Currency (default PLN)", "type": 3, "required": False},
            {
                "name": "wrapper",
                "description": "IKE, IKZE, OKI, or regular (default)",
                "type": 3,
                "required": False,
            },
            {"name": "id", "description": "Purchase row id (edit/remove)", "type": 3, "required": False},
        ],
    },
    {
        "name": "source",
        "description": "List or request sources",
        "options": [
            {
                "name": "action",
                "description": "request or list",
                "type": 3,
                "required": True,
                "choices": [
                    {"name": "request", "value": "request"},
                    {"name": "list", "value": "list"},
                ],
            },
            {"name": "url", "description": "Source URL (request)", "type": 3, "required": False},
            {"name": "name", "description": "Source name (request)", "type": 3, "required": False},
        ],
    },
    {
        "name": "investor",
        "description": "Request public portfolio tracking",
        "options": [
            {
                "name": "action",
                "description": "request",
                "type": 3,
                "required": True,
                "choices": [{"name": "request", "value": "request"}],
            },
            {"name": "portfolio", "description": "Portfolio name/url", "type": 3, "required": False},
        ],
    },
    {
        "name": "myfund",
        "description": "Manage myfund wallet linking",
        "options": [
            {
                "name": "action",
                "description": "link or unlink",
                "type": 3,
                "required": True,
                "choices": [
                    {"name": "link", "value": "link"},
                    {"name": "unlink", "value": "unlink"},
                ],
            }
        ],
    },
    {
        "name": "settings",
        "description": "Subscriber settings",
        "options": [
            {
                "name": "action",
                "description": "language",
                "type": 3,
                "required": True,
                "choices": [{"name": "language", "value": "language"}],
            },
            {
                "name": "language",
                "description": "pl or en",
                "type": 3,
                "required": True,
                "choices": [
                    {"name": "pl", "value": "pl"},
                    {"name": "en", "value": "en"},
                ],
            },
        ],
    },
    {
        "name": "config",
        "description": "Show your subscriber configuration",
        "options": [
            {
                "name": "action",
                "description": "show",
                "type": 3,
                "required": True,
                "choices": [{"name": "show", "value": "show"}],
            }
        ],
    },
    {"name": "status", "description": "Show MarketMind status", "options": []},
]


def verify_signature(
    *, public_key_hex: str, signature_hex: str, timestamp: str, body: bytes
) -> bool:
    """Verify Discord's Ed25519 signature over timestamp + raw request body."""
    if not public_key_hex or not signature_hex or not timestamp:
        return False
    try:
        key_bytes = bytes.fromhex(public_key_hex.strip())
        signature = bytes.fromhex(signature_hex.strip())
        key = Ed25519PublicKey.from_public_bytes(key_bytes)
        key.verify(signature, timestamp.encode("utf-8") + body)
        return True
    except (ValueError, InvalidSignature):
        return False


def _flatten_options(options: list[dict[str, Any]] | None) -> dict[str, str]:
    values: dict[str, str] = {}
    for option in options or []:
        name = str(option.get("name") or "")
        if name and option.get("value") is not None:
            values[name] = str(option.get("value"))
        nested = option.get("options")
        if isinstance(nested, list):
            values.update(_flatten_options(nested))
            if name and "action" not in values:
                values["action"] = name
    return values


def _parse_decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() and number > 0 else None


def _reply(text: str, ephemeral: bool = False) -> dict[str, Any]:
    return {"content": text, "ephemeral": ephemeral}


def _handle_track(
    conn: sqlite3.Connection, subscriber: sqlite3.Row, options: dict[str, str]
) -> dict[str, Any]:
    action = options.get("action", "").lower()
    ticker = options.get("ticker", "").strip().upper()
    if action not in {"add", "remove"} or not ticker:
        return _reply("Usage: /track action:add|remove ticker:<symbol>", ephemeral=True)
    row = conn.execute(
        "SELECT id, ticker FROM symbols WHERE active = 1 AND UPPER(ticker) = ? "
        "ORDER BY CASE WHEN exchange = 'GPW' THEN 0 ELSE 1 END LIMIT 1",
        (ticker,),
    ).fetchone()
    if row is None:
        return _reply(f"Unknown symbol: {ticker}", ephemeral=True)
    now_iso = datetime.now(UTC).isoformat(timespec="seconds")
    if action == "add":
        conn.execute(
            "INSERT OR IGNORE INTO subscriber_tracked_symbols "
            "(subscriber_id, symbol_id, created_at) VALUES (?, ?, ?)",
            (subscriber["id"], row["id"], now_iso),
        )
        conn.commit()
        record_audit(
            conn,
            subscriber_id=int(subscriber["id"]),
            action="track_add",
            payload={"ticker": row["ticker"]},
        )
        return _reply(f"Tracking added: {row['ticker']}")
    conn.execute(
        "DELETE FROM subscriber_tracked_symbols WHERE subscriber_id = ? AND symbol_id = ?",
        (subscriber["id"], row["id"]),
    )
    conn.commit()
    record_audit(
        conn,
        subscriber_id=int(subscriber["id"]),
        action="track_remove",
        payload={"ticker": row["ticker"]},
    )
    return _reply(f"Tracking removed: {row['ticker']}")


def _handle_purchase(
    conn: sqlite3.Connection, subscriber: sqlite3.Row, options: dict[str, str]
) -> dict[str, Any]:
    action = options.get("action", "").lower()
    now_iso = datetime.now(UTC).isoformat(timespec="seconds")
    if action == "add":
        symbol = options.get("symbol", "").strip().upper()
        qty = _parse_decimal(options.get("qty"))
        price = _parse_decimal(options.get("price"))
        currency = options.get("currency", "PLN").strip().upper() or "PLN"
        wrapper_raw = options.get("wrapper", "").strip()
        wrapper_map = {
            "": "regular",
            "regular": "regular",
            "ike": "IKE",
            "ikze": "IKZE",
            "oki": "OKI",
        }
        wrapper = wrapper_map.get(wrapper_raw.lower())
        if not symbol or qty is None or price is None or wrapper is None:
            return _reply(
                "Usage: /purchase action:add symbol:<ticker> qty:<n> price:<p> "
                "[currency:PLN] [wrapper:IKE|IKZE|OKI|regular]",
                ephemeral=True,
            )
        cur = conn.execute(
            "INSERT INTO subscriber_purchases "
            "(subscriber_id, symbol, asset_type, qty, price, currency, purchased_at, "
            " wrapper, source, created_at, updated_at) "
            "VALUES (?, ?, 'stock', ?, ?, ?, ?, ?, 'manual', ?, ?)",
            (
                subscriber["id"],
                symbol,
                format(qty, "f"),
                format(price, "f"),
                currency,
                options.get("purchased_at")
                or datetime.now(UTC).date().isoformat(),
                wrapper,
                now_iso,
                now_iso,
            ),
        )
        conn.commit()
        purchase_id = int(cur.lastrowid)
        record_audit(
            conn,
            subscriber_id=int(subscriber["id"]),
            action="purchase_add",
            payload={"id": purchase_id, "symbol": symbol, "wrapper": wrapper},
        )
        return _reply(f"Purchase added: #{purchase_id} {symbol} ({wrapper})")
    purchase_id_raw = options.get("id", "").strip()
    if not purchase_id_raw.isdigit():
        symbol = options.get("symbol", "").strip().upper()
        if symbol:
            row = conn.execute(
                "SELECT id FROM subscriber_purchases WHERE subscriber_id = ? "
                "AND UPPER(symbol) = ? ORDER BY id DESC LIMIT 1",
                (subscriber["id"], symbol),
            ).fetchone()
            purchase_id_raw = str(row["id"]) if row else ""
    if not purchase_id_raw.isdigit():
        return _reply("Provide id:<purchase_id> or symbol:<ticker>", ephemeral=True)
    purchase_id = int(purchase_id_raw)
    owned = conn.execute(
        "SELECT * FROM subscriber_purchases WHERE id = ? AND subscriber_id = ?",
        (purchase_id, subscriber["id"]),
    ).fetchone()
    if owned is None:
        return _reply(f"Purchase not found: #{purchase_id}", ephemeral=True)
    if action == "remove":
        conn.execute(
            "DELETE FROM subscriber_purchases WHERE id = ? AND subscriber_id = ?",
            (purchase_id, subscriber["id"]),
        )
        conn.commit()
        record_audit(
            conn,
            subscriber_id=int(subscriber["id"]),
            action="purchase_remove",
            payload={"id": purchase_id},
        )
        return _reply(f"Purchase removed: #{purchase_id}")
    if action == "edit":
        qty = _parse_decimal(options.get("qty"))
        price = _parse_decimal(options.get("price"))
        if qty is None and price is None and not options.get("wrapper") and not options.get("currency"):
            return _reply("Nothing to edit; provide qty, price, currency, or wrapper.", ephemeral=True)
        wrapper = owned["wrapper"]
        if options.get("wrapper"):
            wrapper_map = {"regular": "regular", "ike": "IKE", "ikze": "IKZE", "oki": "OKI"}
            mapped = wrapper_map.get(options["wrapper"].lower())
            if mapped is None:
                return _reply("wrapper must be IKE, IKZE, OKI, or regular", ephemeral=True)
            wrapper = mapped
        conn.execute(
            "UPDATE subscriber_purchases SET qty = ?, price = ?, currency = ?, "
            "wrapper = ?, updated_at = ? WHERE id = ? AND subscriber_id = ?",
            (
                format(qty, "f") if qty is not None else owned["qty"],
                format(price, "f") if price is not None else owned["price"],
                options.get("currency", owned["currency"]).strip().upper() or owned["currency"],
                wrapper,
                now_iso,
                purchase_id,
                subscriber["id"],
            ),
        )
        conn.commit()
        record_audit(
            conn,
            subscriber_id=int(subscriber["id"]),
            action="purchase_edit",
            payload={"id": purchase_id},
        )
        return _reply(f"Purchase updated: #{purchase_id}")
    return _reply("Action must be add, edit, or remove.", ephemeral=True)


def _handle_source(
    conn: sqlite3.Connection, subscriber: sqlite3.Row, options: dict[str, str]
) -> dict[str, Any]:
    action = options.get("action", "").lower()
    if action == "list":
        rows = conn.execute(
            "SELECT kind, name, active FROM sources ORDER BY kind, name LIMIT 50"
        ).fetchall()
        if not rows:
            return _reply("No sources are configured yet.", ephemeral=True)
        lines = [f"- {r['kind']}: {r['name']} ({'active' if r['active'] else 'inactive'})" for r in rows]
        return _reply("Sources:\n" + "\n".join(lines), ephemeral=True)
    if action == "request":
        url = options.get("url", "").strip()
        name = options.get("name", "").strip()
        if not url:
            return _reply("Usage: /source action:request url:<url> [name:<name>]", ephemeral=True)
        record_audit(
            conn,
            subscriber_id=int(subscriber["id"]),
            action="source_request",
            payload={"url": url, "name": name},
        )
        return _reply("Source request recorded for owner review.", ephemeral=True)
    return _reply("Action must be request or list.", ephemeral=True)


def _handle_investor(
    conn: sqlite3.Connection, subscriber: sqlite3.Row, options: dict[str, str]
) -> dict[str, Any]:
    if options.get("action", "").lower() != "request":
        return _reply("Action must be request.", ephemeral=True)
    record_audit(
        conn,
        subscriber_id=int(subscriber["id"]),
        action="investor_request",
        payload={"portfolio": options.get("portfolio", "").strip()},
    )
    return _reply("Investor tracking request recorded for owner review.", ephemeral=True)


def _handle_myfund(
    conn: sqlite3.Connection, subscriber: sqlite3.Row, options: dict[str, str]
) -> dict[str, Any]:
    action = options.get("action", "").lower()
    if action == "link":
        return _reply(
            "myfund linking uses a dedicated modal/key flow (Phase 6.6); "
            "do not paste API keys or credentials in channel text.",
            ephemeral=True,
        )
    if action == "unlink":
        record_audit(
            conn,
            subscriber_id=int(subscriber["id"]),
            action="myfund_unlink_request",
            payload={},
        )
        return _reply("No linked myfund wallet is stored for this subscriber yet.", ephemeral=True)
    return _reply("Action must be link or unlink.", ephemeral=True)


def _handle_settings(
    conn: sqlite3.Connection, subscriber: sqlite3.Row, options: dict[str, str]
) -> dict[str, Any]:
    action = options.get("action", "").lower()
    language = options.get("language", "").lower()
    if action != "language" or language not in {"pl", "en"}:
        return _reply("Usage: /settings action:language language:pl|en", ephemeral=True)
    now_iso = datetime.now(UTC).isoformat(timespec="seconds")
    conn.execute(
        "UPDATE subscribers SET language = ?, updated_at = ? WHERE id = ?",
        (language, now_iso, subscriber["id"]),
    )
    conn.commit()
    record_audit(
        conn,
        subscriber_id=int(subscriber["id"]),
        action="settings_language",
        payload={"language": language},
    )
    if language == "pl":
        return _reply("Język ustawiony na polski.")
    return _reply("Language set to English.")


def _handle_config(
    conn: sqlite3.Connection, subscriber: sqlite3.Row, options: dict[str, str]
) -> dict[str, Any]:
    if options.get("action", "show").lower() != "show":
        return _reply("Action must be show.", ephemeral=True)
    tracked = conn.execute(
        "SELECT COUNT(*) AS c FROM subscriber_tracked_symbols WHERE subscriber_id = ?",
        (subscriber["id"],),
    ).fetchone()["c"]
    purchases = conn.execute(
        "SELECT COUNT(*) AS c FROM subscriber_purchases WHERE subscriber_id = ?",
        (subscriber["id"],),
    ).fetchone()["c"]
    routes = load_routes(conn, int(subscriber["id"]))
    missing = [key for key in CHANNEL_KEYS if key not in routes]
    lines = [
        f"Role: {subscriber['role']}",
        f"Language: {subscriber['language']}",
        f"Tracked symbols: {tracked}",
        f"Manual purchases: {purchases}",
        f"Provisioned channels: {len(routes)}/{len(CHANNEL_KEYS)}",
    ]
    if missing:
        lines.append("Missing channels: " + ", ".join(missing))
    return _reply("\n".join(lines), ephemeral=True)


def _handle_status(
    conn: sqlite3.Connection, subscriber: sqlite3.Row, options: dict[str, str]
) -> dict[str, Any]:
    subscribers = conn.execute("SELECT COUNT(*) AS c FROM subscribers").fetchone()["c"]
    sources = conn.execute("SELECT COUNT(*) AS c FROM sources WHERE active = 1").fetchone()["c"]
    last_job = conn.execute(
        "SELECT job, status, started_at FROM job_runs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    lines = [
        f"Subscribers: {subscribers}",
        f"Active sources: {sources}",
    ]
    if last_job is not None:
        lines.append(f"Last job: {last_job['job']} ({last_job['status']})")
    return _reply("\n".join(lines), ephemeral=True)


def process_interaction(
    conn: sqlite3.Connection,
    settings: Settings,
    body: dict[str, Any],
    *,
    discord_client: httpx.Client | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Process a verified application command; return follow-up payload."""
    if body.get("type") != INTERACTION_APPLICATION_COMMAND:
        return _reply("Unsupported interaction.", ephemeral=True)
    guild_id = str(body.get("guild_id") or "")
    configured_guild = str(settings.discord_guild_id or "").strip()
    if configured_guild and guild_id != configured_guild:
        return _reply("This MarketMind instance is bound to another server.", ephemeral=True)
    member = body.get("member") or {}
    user = member.get("user") or body.get("user") or {}
    discord_user_id = str(user.get("id") or "")
    if not discord_user_id:
        return _reply("Interaction has no user identity.", ephemeral=True)
    roles = [str(r) for r in (member.get("roles") or [])]
    owner_role = str(settings.discord_owner_role_id or "").strip()
    role = "owner" if owner_role and owner_role in roles else "subscriber"
    display_name = str(
        member.get("nick") or user.get("global_name") or user.get("username") or ""
    ) or None
    try:
        subscriber = ensure_subscriber(
            conn,
            discord_user_id=discord_user_id,
            display_name=display_name,
            role=role,
            now=now,
        )
    except ProvisioningError as exc:
        return _reply(f"Subscriber error: {exc}", ephemeral=True)

    # Provision private channels on first interaction if bot credentials exist.
    provision_error = None
    if (
        str(settings.discord_bot_token or "").strip()
        and guild_id
        and (configured_guild == "" or guild_id == configured_guild)
    ):
        try:
            own_client = discord_client is None
            http = discord_client or httpx.Client(timeout=10.0)
            try:
                provision_subscriber_channels(
                    conn,
                    subscriber_id=int(subscriber["id"]),
                    guild_id=guild_id,
                    token=str(settings.discord_bot_token),
                    client=http,
                    now=now,
                )
            finally:
                if own_client:
                    http.close()
        except ProvisioningError as exc:
            provision_error = str(exc)

    data = body.get("data") or {}
    command = str(data.get("name") or "").lower()
    options = _flatten_options(data.get("options"))
    handlers = {
        "track": _handle_track,
        "purchase": _handle_purchase,
        "source": _handle_source,
        "investor": _handle_investor,
        "myfund": _handle_myfund,
        "settings": _handle_settings,
        "config": _handle_config,
        "status": _handle_status,
    }
    handler = handlers.get(command)
    if handler is None:
        result = _reply(f"Unknown command: /{command}", ephemeral=True)
    else:
        result = handler(conn, subscriber, options)
    if provision_error:
        result["content"] = str(result.get("content") or "") + (
            f"\nChannel provisioning note: {provision_error}"
        )
    result["language"] = get_subscriber_language(conn, int(subscriber["id"]))
    return result


def send_followup(
    *,
    settings: Settings,
    application_id: str,
    interaction_token: str,
    content: str,
    ephemeral: bool = False,
    client: httpx.Client | None = None,
) -> None:
    url = (
        f"{DISCORD_API_BASE}/webhooks/{application_id}/{interaction_token}"
        "/messages/@original"
    )
    payload: dict[str, Any] = {"content": content[:2000]}
    if ephemeral:
        payload["flags"] = EPHEMERAL_FLAG
    own = client is None
    http = client or httpx.Client(timeout=10.0)
    try:
        http.patch(url, json=payload)
    finally:
        if own:
            http.close()


def register_commands(
    *,
    settings: Settings,
    application_id: str | None = None,
    client: httpx.Client | None = None,
) -> list[dict[str, Any]]:
    """Register the slash-command surface with Discord (idempotent overwrite)."""
    token = str(settings.discord_bot_token or "").strip()
    app_id = str(application_id or settings.discord_application_id or "").strip()
    if not token or not app_id:
        raise ProvisioningError(
            "DISCORD_BOT_TOKEN and DISCORD_APPLICATION_ID are required to register commands"
        )
    own = client is None
    http = client or httpx.Client(timeout=10.0)
    try:
        response = http.put(
            f"{DISCORD_API_BASE}/applications/{app_id}/commands",
            headers={
                "Authorization": f"Bot {token}",
                "Content-Type": "application/json",
            },
            json=COMMAND_DEFINITIONS,
        )
    finally:
        if own:
            http.close()
    if response.status_code not in (200, 201):
        raise ProvisioningError(
            f"Discord command registration failed: HTTP {response.status_code}"
        )
    try:
        data = response.json()
    except ValueError:
        return []
    return data if isinstance(data, list) else []


router = APIRouter()


def _background_followup(
    db: Any,
    settings: Settings,
    body: dict[str, Any],
    application_id: str,
    token: str,
) -> None:
    try:
        conn = db.connection()
        http = httpx.Client(timeout=10.0)
        try:
            result = process_interaction(
                conn, settings, body, discord_client=http
            )
            send_followup(
                settings=settings,
                application_id=application_id,
                interaction_token=token,
                content=str(result.get("content") or ""),
                ephemeral=bool(result.get("ephemeral")),
                client=http,
            )
        finally:
            http.close()
    except Exception:
        try:
            send_followup(
                settings=settings,
                application_id=application_id,
                interaction_token=token,
                content="MarketMind could not process this command.",
                ephemeral=True,
            )
        except Exception:
            pass


@router.post("/discord/interactions")
async def discord_interactions(
    request: Request, background_tasks: BackgroundTasks
) -> JSONResponse:
    settings: Settings = request.app.state.settings
    body_bytes = await request.body()
    signature = request.headers.get("X-Signature-Ed25519", "")
    timestamp = request.headers.get("X-Signature-Timestamp", "")
    if not verify_signature(
        public_key_hex=str(settings.discord_public_key or ""),
        signature_hex=signature,
        timestamp=timestamp,
        body=body_bytes,
    ):
        return JSONResponse({"detail": "invalid request signature"}, status_code=401)
    try:
        body = json.loads(body_bytes.decode("utf-8"))
    except ValueError:
        return JSONResponse({"detail": "invalid JSON"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"detail": "invalid interaction"}, status_code=400)
    if body.get("type") == INTERACTION_PING:
        return JSONResponse({"type": RESPONSE_PONG})
    if body.get("type") == INTERACTION_APPLICATION_COMMAND:
        application_id = str(body.get("application_id") or "")
        token = str(body.get("token") or "")
        background_tasks.add_task(
            _background_followup,
            request.app.state.db,
            settings,
            body,
            application_id,
            token,
        )
        return JSONResponse({"type": RESPONSE_DEFERRED_CHANNEL_MESSAGE})
    return JSONResponse(
        {
            "type": RESPONSE_CHANNEL_MESSAGE,
            "data": {
                "content": "Unsupported interaction type.",
                "flags": EPHEMERAL_FLAG,
            },
        }
    )
