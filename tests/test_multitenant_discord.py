"""Phase 6.1–6.3 guards: subscriber schema, interactions endpoint, provisioning.

Covers owner-role enforcement, per-subscriber DB channel routing, idempotent
bot category/channel creation with privacy overwrites, Ed25519 signature
verification + deferred ack/follow-up, slash-command mutations/audit rows,
language preference in composer, and command registration.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from app.briefing import composer
from app.config.settings import Settings
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.discord import interactions as di
from app.discord.delivery import deliver_briefings
from app.discord.provisioning import (
    CHANNEL_KEYS,
    OwnerConflictError,
    ensure_subscriber,
    get_subscriber_language,
    load_routes,
    provision_subscriber_channels,
    resolve_owner_routes,
)
from app.main import create_app

NOW = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "mt.db")
    apply_migrations(conn)
    return conn


def _settings(monkeypatch, **overrides) -> Settings:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_ADMIN_PASSWORD", "x")
    monkeypatch.setenv("SECRET_MASTER_KEY", "test-master-key-0123456789abcdef")
    for key in (
        "DISCORD_PUBLIC_KEY",
        "DISCORD_BOT_TOKEN",
        "DISCORD_APPLICATION_ID",
        "DISCORD_OWNER_ROLE_ID",
        "DISCORD_GUILD_ID",
        "DISCORD_CHANNEL_ROUTES",
        "DISCORD_DAILY_BRIEFING_WEBHOOK",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in overrides.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


class _DiscordMock:
    def __init__(self):
        self.calls: list[dict] = []
        self.next_id = 0
        self.fail_on_key: str | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = None
        if request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                body = None
        self.calls.append(
            {
                "method": request.method,
                "path": request.url.path,
                "body": body,
                "auth": request.headers.get("authorization"),
            }
        )
        if request.method == "GET" and request.url.path.endswith("/users/@me"):
            return httpx.Response(200, json={"id": "bot-1"})
        if request.method == "POST" and "/channels" in request.url.path:
            if self.fail_on_key and body and body.get("name") == self.fail_on_key:
                return httpx.Response(500, json={"message": "boom"})
            self.next_id += 1
            kind = body.get("type") if body else 0
            return httpx.Response(
                200,
                json={"id": "cat-1" if kind == 4 else f"ch-{self.next_id}"},
            )
        return httpx.Response(404, json={"message": "not found"})

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def test_owner_role_single_owner_and_language_preference(tmp_path):
    conn = _conn(tmp_path)
    try:
        owner = ensure_subscriber(
            conn,
            discord_user_id="owner-1",
            display_name="Owner",
            role="owner",
            now=NOW,
        )
        assert owner["role"] == "owner"
        assert owner["language"] == "pl"
        assert get_subscriber_language(conn) == "pl"
        member = ensure_subscriber(
            conn, discord_user_id="member-1", display_name="Member", role="subscriber", now=NOW
        )
        assert member["role"] == "subscriber"
        assert conn.execute(
            "SELECT COUNT(*) AS c FROM subscriber_profiles"
        ).fetchone()["c"] == 2
        try:
            ensure_subscriber(conn, discord_user_id="other", role="owner", now=NOW)
        except OwnerConflictError:
            pass
        else:
            raise AssertionError("second owner must be rejected")
        ensure_subscriber(
            conn, discord_user_id="owner-1", role="owner", language="en", now=NOW
        )
        assert get_subscriber_language(conn) == "en"
        assert get_subscriber_language(conn, int(member["id"])) == "pl"
    finally:
        conn.close()


def test_provisioning_creates_private_category_and_fixed_channels_idempotent(tmp_path):
    conn = _conn(tmp_path)
    try:
        sub = ensure_subscriber(
            conn,
            discord_user_id="user-1",
            display_name="Alice",
            role="owner",
            now=NOW,
        )
        mock = _DiscordMock()
        with mock.client() as client:
            routes = provision_subscriber_channels(
                conn,
                subscriber_id=int(sub["id"]),
                guild_id="guild-1",
                token="SECRET-TOKEN",
                client=client,
                now=NOW,
            )
        assert set(routes) == set(CHANNEL_KEYS)
        assert len(routes) == 8
        assert load_routes(conn, int(sub["id"])) == routes
        assert resolve_owner_routes(conn) == routes
        # 1 GET /users/@me + 1 category + 8 channels
        post_calls = [c for c in mock.calls if c["method"] == "POST"]
        assert len(post_calls) == 9
        assert all(c["auth"] == "Bot SECRET-TOKEN" for c in mock.calls)
        category = post_calls[0]["body"]
        assert category["type"] == 4
        assert category["name"] == f"marketmind-{sub['id']}"
        overwrites = {o["id"]: o for o in category["permission_overwrites"]}
        assert overwrites["guild-1"]["type"] == 0
        assert int(overwrites["guild-1"]["deny"]) >= 1024  # view channel denied
        alice = overwrites["user-1"]
        assert alice["type"] == 1
        assert (int(alice["allow"]) & 1024) == 1024  # view channel
        assert (int(alice["deny"]) & 16) == 16  # manage channels denied
        assert (int(alice["deny"]) & (1 << 28)) != 0  # manage roles denied
        assert (int(alice["deny"]) & 2048) != 0  # send messages denied
        bot = overwrites["bot-1"]
        assert (int(bot["allow"]) & 2048) == 2048  # send messages
        assert (int(bot["allow"]) & 16) == 16  # manage channels
        names = [c["body"]["name"] for c in post_calls[1:]]
        assert names == list(CHANNEL_KEYS)
        assert all(c["body"]["parent_id"] == "cat-1" for c in post_calls[1:])
        assert all(c["body"]["type"] == 0 for c in post_calls[1:])
        crypto = next(c for c in post_calls if c["body"].get("name") == "crypto")
        assert "Under construction" in crypto["body"]["topic"]
        # Public privacy: @everyone explicitly denied; no route for other users.
        rows = conn.execute(
            "SELECT channel_key, discord_channel_id, category_id FROM subscriber_channel_routes"
        ).fetchall()
        assert len(rows) == 8
        assert all(r["category_id"] == "cat-1" for r in rows)

        # Idempotent second call: zero HTTP calls.
        mock2 = _DiscordMock()
        with mock2.client() as client:
            routes2 = provision_subscriber_channels(
                conn,
                subscriber_id=int(sub["id"]),
                guild_id="guild-1",
                token="SECRET-TOKEN",
                client=client,
                now=NOW,
            )
        assert routes2 == routes
        assert mock2.calls == []
    finally:
        conn.close()


def test_second_subscriber_gets_own_private_category(tmp_path):
    conn = _conn(tmp_path)
    try:
        s1 = ensure_subscriber(conn, discord_user_id="u1", role="owner", now=NOW)
        s2 = ensure_subscriber(conn, discord_user_id="u2", role="subscriber", now=NOW)
        mock = _DiscordMock()
        with mock.client() as client:
            r1 = provision_subscriber_channels(
                conn, subscriber_id=int(s1["id"]), guild_id="g", token="t", client=client, now=NOW
            )
            r2 = provision_subscriber_channels(
                conn, subscriber_id=int(s2["id"]), guild_id="g", token="t", client=client, now=NOW
            )
        assert len(r1) == 8 and len(r2) == 8
        assert set(r1.values()).isdisjoint(set(r2.values()))
        categories = [
            c["body"]
            for c in mock.calls
            if c["method"] == "POST" and c["body"] and c["body"].get("type") == 4
        ]
        assert len(categories) == 2
        assert categories[0]["name"] != categories[1]["name"]
        assert all(
            any(o["id"] == "u1" for o in categories[0]["permission_overwrites"])
            for _ in [0]
        )
        assert all(
            any(o["id"] == "u2" for o in categories[1]["permission_overwrites"])
            for _ in [0]
        )
    finally:
        conn.close()


def test_delivery_uses_provisioned_owner_routes_without_env_routes(monkeypatch, tmp_path):
    conn = _conn(tmp_path)
    try:
        owner = ensure_subscriber(conn, discord_user_id="owner", role="owner", now=NOW)
        for key in CHANNEL_KEYS:
            conn.execute(
                "INSERT INTO subscriber_channel_routes "
                "(subscriber_id, channel_key, discord_channel_id, category_id, "
                " created_at, updated_at) VALUES (?, ?, ?, 'cat', ?, ?)",
                (owner["id"], key, f"chan-{key}", NOW.isoformat(), NOW.isoformat()),
            )
        conn.execute(
            "INSERT INTO briefings (date, channel, payload_json, status) "
            "VALUES ('2026-12-31', 'daily', ?, 'composed')",
            (json.dumps({"text": "Daily briefing"}),),
        )
        conn.commit()
        settings = _settings(monkeypatch, DISCORD_BOT_TOKEN="SECRET-BOT")
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(200, json={"id": "1"})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        outcome = deliver_briefings(
            conn,
            settings=settings,
            client=client,
            now=datetime(2026, 12, 31, 19, 10, tzinfo=UTC),
            day=date(2026, 12, 31),
        )
        assert outcome.status == "ok"
        assert outcome.counts["mode"] == "bot"
        assert outcome.counts["sent"] == 1
        assert seen == [
            "https://discord.com/api/v10/channels/chan-daily/messages"
        ]
    finally:
        conn.close()


def test_composer_uses_owner_language_preference(tmp_path):
    conn = _conn(tmp_path)
    try:
        ensure_subscriber(
            conn, discord_user_id="owner", role="owner", language="en", now=NOW
        )
        outcome = composer.compose_briefing(
            conn, day=date(2026, 12, 31), now=NOW
        )
        assert outcome.status in {"ok", "partial"}
        row = conn.execute(
            "SELECT payload_json FROM briefings WHERE date='2026-12-31' AND channel='daily'"
        ).fetchone()
        data = json.loads(row["payload_json"])
        assert "Daily briefing" in data["text"]
        assert data["language"] == "en"
    finally:
        conn.close()


def _signed_request(settings: Settings, body: dict, private_key):
    raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
    timestamp = "1700000000"
    signature = private_key.sign(timestamp.encode() + raw)
    headers = {
        "X-Signature-Ed25519": signature.hex(),
        "X-Signature-Timestamp": timestamp,
        "Content-Type": "application/json",
    }
    return raw, headers


def test_interactions_signature_ping_and_401(monkeypatch, tmp_path):
    private_key = Ed25519PrivateKey.generate()
    public_hex = private_key.public_key().public_bytes(
        Encoding.Raw, PublicFormat.Raw
    ).hex()
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "inter.db"))
    monkeypatch.setenv("APP_ADMIN_PASSWORD", "x")
    monkeypatch.setenv("SECRET_MASTER_KEY", "test-master-key-0123456789abcdef")
    monkeypatch.setenv("DISCORD_PUBLIC_KEY", public_hex)
    app = create_app(Settings(_env_file=None))
    with TestClient(app) as client:
        raw, headers = _signed_request(Settings(_env_file=None), {"type": 1}, private_key)
        resp = client.post("/discord/interactions", content=raw, headers=headers)
        assert resp.status_code == 200
        assert resp.json() == {"type": 1}
        bad = client.post(
            "/discord/interactions",
            content=raw,
            headers={**headers, "X-Signature-Ed25519": "00" * 64},
        )
        assert bad.status_code == 401


def test_interactions_deferred_ack_and_background_followup(monkeypatch, tmp_path):
    private_key = Ed25519PrivateKey.generate()
    public_hex = private_key.public_key().public_bytes(
        Encoding.Raw, PublicFormat.Raw
    ).hex()
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "inter2.db"))
    monkeypatch.setenv("APP_ADMIN_PASSWORD", "x")
    monkeypatch.setenv("SECRET_MASTER_KEY", "test-master-key-0123456789abcdef")
    monkeypatch.setenv("DISCORD_PUBLIC_KEY", public_hex)
    monkeypatch.setenv("DISCORD_OWNER_ROLE_ID", "owner-role")
    monkeypatch.setenv("DISCORD_GUILD_ID", "guild-1")
    settings = Settings(_env_file=None)
    captured: list[dict] = []

    def fake_followup(**kwargs):
        captured.append(kwargs)

    monkeypatch.setattr(di, "send_followup", fake_followup)
    app = create_app(settings)
    body = {
        "type": 2,
        "application_id": "app-1",
        "token": "interaction-token",
        "guild_id": "guild-1",
        "member": {
            "user": {"id": "owner-user", "username": "Owner"},
            "roles": ["owner-role"],
        },
        "data": {
            "name": "settings",
            "options": [
                {"name": "action", "value": "language"},
                {"name": "language", "value": "en"},
            ],
        },
    }
    with TestClient(app) as client:
        raw, headers = _signed_request(settings, body, private_key)
        resp = client.post("/discord/interactions", content=raw, headers=headers)
        assert resp.status_code == 200
        assert resp.json() == {"type": 5}
        assert len(captured) == 1
        assert captured[0]["application_id"] == "app-1"
        assert captured[0]["interaction_token"] == "interaction-token"
        assert "Language set to English." in captured[0]["content"]
        conn = connect(tmp_path / "inter2.db")
        try:
            sub = conn.execute("SELECT * FROM subscribers").fetchone()
            assert sub["discord_user_id"] == "owner-user"
            assert sub["role"] == "owner"
            assert sub["language"] == "en"
            audit = conn.execute("SELECT action FROM audit_log").fetchall()
            assert [r["action"] for r in audit] == ["settings_language"]
        finally:
            conn.close()


def test_commands_provision_track_purchase_source_config_audit(tmp_path):
    conn = _conn(tmp_path)
    try:
        conn.execute(
            "INSERT INTO symbols (ticker, exchange, name, active, asset_class, currency) "
            "VALUES ('PKO', 'GPW', 'PKO', 1, 'stock', 'PLN')"
        )
        conn.execute(
            "INSERT INTO sources (kind, name, url, active) VALUES ('rss', 'Example', 'https://example.test/rss', 1)"
        )
        conn.commit()
        mock = _DiscordMock()
        settings = Settings(
            _env_file=None,
            APP_ADMIN_PASSWORD="x",
            SECRET_MASTER_KEY="test-master-key-0123456789abcdef",
            DISCORD_BOT_TOKEN="SECRET-TOKEN",
            DISCORD_GUILD_ID="guild-1",
            DISCORD_OWNER_ROLE_ID="owner-role",
        )
        body = {
            "type": 2,
            "application_id": "app-1",
            "token": "tok",
            "guild_id": "guild-1",
            "member": {
                "user": {"id": "owner-user", "username": "Owner"},
                "roles": ["owner-role"],
            },
            "data": {
                "name": "track",
                "options": [
                    {"name": "action", "value": "add"},
                    {"name": "ticker", "value": "pko"},
                ],
            },
        }
        with mock.client() as client:
            result = di.process_interaction(
                conn, settings, body, discord_client=client, now=NOW
            )
        assert "Tracking added: PKO" in result["content"]
        sub = conn.execute("SELECT * FROM subscribers").fetchone()
        assert sub["role"] == "owner"
        assert len(load_routes(conn, int(sub["id"]))) == 8

        def run(data, **kwargs):
            mock2 = _DiscordMock()
            with mock2.client() as c:
                return di.process_interaction(
                    conn,
                    settings,
                    {
                        "type": 2,
                        "application_id": "app-1",
                        "token": "tok",
                        "guild_id": "guild-1",
                        "member": {
                            "user": {"id": "owner-user", "username": "Owner"},
                            "roles": ["owner-role"],
                        },
                        "data": data,
                    },
                    discord_client=c,
                    now=NOW,
                )

        purchase = run(
            {
                "name": "purchase",
                "options": [
                    {"name": "action", "value": "add"},
                    {"name": "symbol", "value": "PKO"},
                    {"name": "qty", "value": "10"},
                    {"name": "price", "value": "55.5"},
                ]
            }
        )
        assert "Purchase added" in purchase["content"]
        row = conn.execute("SELECT * FROM subscriber_purchases").fetchone()
        assert row["wrapper"] == "regular"  # omitted wrapper default
        edit = run(
            {
                "name": "purchase",
                "options": [
                    {"name": "action", "value": "edit"},
                    {"name": "id", "value": str(row["id"])},
                    {"name": "qty", "value": "12"},
                    {"name": "wrapper", "value": "IKE"},
                ]
            }
        )
        assert "Purchase updated" in edit["content"]
        row2 = conn.execute("SELECT * FROM subscriber_purchases WHERE id=?", (row["id"],)).fetchone()
        assert row2["qty"] == "12" and row2["wrapper"] == "IKE"
        remove = run(
            {
                "name": "purchase",
                "options": [
                    {"name": "action", "value": "remove"},
                    {"name": "id", "value": str(row["id"])},
                ]
            }
        )
        assert "Purchase removed" in remove["content"]

        cfg = run(
            {
                "name": "config",
                "options": [{"name": "action", "value": "show"}],
            }
        )
        assert "Role: owner" in cfg["content"]
        assert "Provisioned channels: 8/8" in cfg["content"]
        assert "Tracked symbols: 1" in cfg["content"]

        source_list = run(
            {
                "name": "source",
                "options": [{"name": "action", "value": "list"}],
            }
        )
        assert "rss: Example" in source_list["content"]
        source_req = run(
            {
                "name": "source",
                "options": [
                    {"name": "action", "value": "request"},
                    {"name": "url", "value": "https://new.example/rss"},
                    {"name": "name", "value": "New"},
                ]
            }
        )
        assert "recorded" in source_req["content"]
        lang = run(
            {
                "name": "settings",
                "options": [
                    {"name": "action", "value": "language"},
                    {"name": "language", "value": "pl"},
                ]
            }
        )
        assert "polski" in lang["content"]
        status = run({"name": "status", "options": []})
        assert "Subscribers: 1" in status["content"]
        myfund = run(
            {
                "name": "myfund",
                "options": [{"name": "action", "value": "link"}],
            }
        )
        assert "do not paste" in myfund["content"].lower()
        actions = [r["action"] for r in conn.execute("SELECT action FROM audit_log ORDER BY id").fetchall()]
        assert actions == [
            "track_add",
            "purchase_add",
            "purchase_edit",
            "purchase_remove",
            "source_request",
            "settings_language",
        ]
    finally:
        conn.close()


def test_interaction_rejects_wrong_guild_and_provision_failure_is_reported(tmp_path):
    conn = _conn(tmp_path)
    try:
        settings = Settings(
            _env_file=None,
            APP_ADMIN_PASSWORD="x",
            SECRET_MASTER_KEY="test-master-key-0123456789abcdef",
            DISCORD_BOT_TOKEN="tok",
            DISCORD_GUILD_ID="guild-1",
        )
        wrong = di.process_interaction(
            conn,
            settings,
            {
                "type": 2,
                "guild_id": "other-guild",
                "member": {"user": {"id": "u1"}, "roles": []},
                "data": {"name": "status", "options": []},
            },
            now=NOW,
        )
        assert "bound to another server" in wrong["content"]
        mock = _DiscordMock()
        mock.fail_on_key = "etfs"
        with mock.client() as client:
            result = di.process_interaction(
                conn,
                settings,
                {
                    "type": 2,
                    "guild_id": "guild-1",
                    "member": {"user": {"id": "u1"}, "roles": []},
                    "data": {"name": "status", "options": []},
                },
                discord_client=client,
                now=NOW,
            )
        assert "provisioning note" in result["content"].lower()
        assert "Discord API HTTP 500" in result["content"]
        assert "tok" not in result["content"]
    finally:
        conn.close()


def test_register_commands_puts_fixed_command_surface():
    settings = Settings(
        _env_file=None,
        APP_ADMIN_PASSWORD="x",
        SECRET_MASTER_KEY="test-master-key-0123456789abcdef",
        DISCORD_BOT_TOKEN="SECRET-TOKEN",
        DISCORD_APPLICATION_ID="app-1",
    )
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "method": request.method,
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "body": json.loads(request.content),
            }
        )
        return httpx.Response(200, json=[])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = di.register_commands(settings=settings, client=client)
    assert result == []
    assert seen[0]["method"] == "PUT"
    assert seen[0]["url"].endswith("/applications/app-1/commands")
    assert seen[0]["auth"] == "Bot SECRET-TOKEN"
    names = [c["name"] for c in seen[0]["body"]]
    assert names == [
        "track",
        "purchase",
        "source",
        "investor",
        "myfund",
        "settings",
        "config",
        "status",
    ]
